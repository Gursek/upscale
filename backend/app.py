import os
from flask import Flask, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from models.db import db
from flask_jwt_extended import JWTManager
from flask_migrate import Migrate
from datetime import datetime, timedelta, timezone
from sqlalchemy import text


load_dotenv()
migrate = Migrate()


def _database_url(basedir, test_config=None):
    configured_test_url = (test_config or {}).get("SQLALCHEMY_DATABASE_URI")
    if configured_test_url:
        return configured_test_url

    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url:
        return database_url

    runtime_environment = os.getenv("FLASK_ENV", "development").strip().lower()
    is_test = bool((test_config or {}).get("TESTING"))
    if not is_test and runtime_environment not in {"development", "test", "testing"}:
        raise RuntimeError(
            "DATABASE_URL is required outside development/test; "
            "refusing to use the local SQLite fallback."
        )

    return f"sqlite:///{os.path.join(basedir, 'instance', 'upscale.db')}"


def create_app(test_config=None):
    app = Flask(__name__)
    basedir = os.path.abspath(os.path.dirname(__file__))
    database_url = _database_url(basedir, test_config)
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")
    allowed_origins = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
        if origin.strip()
    ]
    app.config["JWT_SECRET_KEY"] = os.getenv("JWT_SECRET_KEY")
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=8)
    app.config["JWT_REFRESH_TOKEN_EXPIRES"] = timedelta(days=30)
    app.config["CHECKOUT_CONTRACT_MODE"] = os.getenv(
        "CHECKOUT_CONTRACT_MODE", "compat"
    ).strip().lower()
    if test_config:
        app.config.update(test_config)

    checkout_contract_mode = str(
        app.config.get("CHECKOUT_CONTRACT_MODE", "compat")
    ).strip().lower()
    if checkout_contract_mode not in {"compat", "strict"}:
        raise RuntimeError(
            "CHECKOUT_CONTRACT_MODE must be either 'compat' or 'strict'"
        )
    app.config["CHECKOUT_CONTRACT_MODE"] = checkout_contract_mode

    if not app.config["SECRET_KEY"] and os.getenv("FLASK_ENV") == "production":
        raise RuntimeError("SECRET_KEY is required in production")
    if not app.config["JWT_SECRET_KEY"] and os.getenv("FLASK_ENV") == "production":
        raise RuntimeError("JWT_SECRET_KEY is required in production")
    app.config["SECRET_KEY"] = app.config["SECRET_KEY"] or "dev-secret-change-me"
    app.config["JWT_SECRET_KEY"] = app.config["JWT_SECRET_KEY"] or "dev-jwt-secret-change-me"

    app.logger.info("checkout_contract_mode=%s", checkout_contract_mode)

    db.init_app(app)
    migrate.init_app(app, db)
    CORS(app, resources={r"/api/*": {"origins": allowed_origins}})
    from services.request_timing import init_request_timing

    init_request_timing(app)
    jwt = JWTManager(app)

    @jwt.user_lookup_loader
    def load_authenticated_membership(_jwt_header, jwt_payload):
        from services.auth_context import load_membership_from_jwt

        return load_membership_from_jwt(jwt_payload)

    @jwt.user_lookup_error_loader
    def invalid_authenticated_membership(_jwt_header, _jwt_payload):
        return jsonify({
            "error": "Authentication context is inactive or invalid"
        }), 401

    @jwt.token_in_blocklist_loader
    def token_in_blocklist(jwt_header, jwt_payload):
        from models.token_blocklist import TokenBlocklist
        from models.user import User

        jti = jwt_payload.get("jti")
        if jti and TokenBlocklist.query.filter_by(jti=jti).first():
            return True

        identity = jwt_payload.get("sub")
        issued_at = jwt_payload.get("iat")
        if not identity or not issued_at:
            return False

        user = db.session.get(User, int(identity), populate_existing=True)
        if not user or not user.tokens_revoked_before:
            return False

        token_issued_at = datetime.fromtimestamp(issued_at, timezone.utc).replace(tzinfo=None)
        return token_issued_at <= user.tokens_revoked_before

    from routes.products import products_bp
    from routes.invoices import invoices_bp
    from routes.inventory import inventory_bp
    from routes.suppliers import suppliers_bp
    from routes.scale import scale_bp
    from routes.auth import auth_bp
    from routes.readings import readings_bp
    from routes.dashboard import dashboard_bp
    from routes.compliance import compliance_bp
    from routes.terminals import terminals_bp
    from routes.cashier_shifts import cashier_shifts_bp
    from routes.staff import staff_bp
    from routes.expenses import expenses_bp
    from routes.payroll import payroll_bp
    from routes.branches import branches_bp
    from routes.returns import returns_bp
    from routes.late_sales import late_sales_bp

    app.register_blueprint(products_bp, url_prefix="/api/products")
    app.register_blueprint(invoices_bp, url_prefix="/api/invoices")
    app.register_blueprint(inventory_bp, url_prefix="/api/inventory")
    app.register_blueprint(suppliers_bp, url_prefix="/api/suppliers")
    app.register_blueprint(scale_bp, url_prefix="/api/scale")
    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(readings_bp, url_prefix="/api/readings")
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(compliance_bp, url_prefix="/api/compliance")
    app.register_blueprint(terminals_bp, url_prefix="/api/terminals")
    app.register_blueprint(cashier_shifts_bp, url_prefix="/api/cashier-shifts")
    app.register_blueprint(staff_bp, url_prefix="/api/staff")
    app.register_blueprint(expenses_bp, url_prefix="/api/expenses")
    app.register_blueprint(payroll_bp, url_prefix="/api/payroll")
    app.register_blueprint(branches_bp, url_prefix="/api/branches")
    app.register_blueprint(returns_bp, url_prefix="/api/returns")
    app.register_blueprint(late_sales_bp, url_prefix="/api/late-sales")

    @app.route("/api/health")
    def health():
        return {"status": "ok"}

    auto_create_db = (
        os.getenv("AUTO_CREATE_DB", "true").lower() == "true"
        and os.getenv("FLASK_ENV") != "production"
    )
    if auto_create_db:
        with app.app_context():
            db.create_all()
            if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite"):
                user_columns = {
                    row[1] for row in db.session.execute(text("PRAGMA table_info(users)")).fetchall()
                }
                for column in ("sells_fish", "sells_veggies"):
                    if column not in user_columns:
                        db.session.execute(text(
                            f"ALTER TABLE users ADD COLUMN {column} BOOLEAN DEFAULT 0"
                        ))
                db.session.commit()

    @app.cli.command("integrity-check")
    def integrity_check_command():
        """Run the daily record integrity checks now (same as the schedule)."""
        from services.integrity import run_scheduled_checks

        counts = run_scheduled_checks()
        print(f"Integrity checks: {counts}")
        if counts["failed"] or counts["errors"]:
            raise SystemExit(1)

    return app

if __name__ == "__main__":
    app = create_app()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5000"))
    app.run(debug=True, host=host, port=port)
