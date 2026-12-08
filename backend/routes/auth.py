from flask import Blueprint, request, jsonify
from sqlalchemy import func, or_
from werkzeug.security import generate_password_hash, check_password_hash
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
)
from datetime import datetime, timedelta, timezone
import os
import random
import smtplib
from email.message import EmailMessage
from models.db import db
from models.branch import Branch
from models.machine_registration import MachineRegistration
from models.membership import Membership
from models.organization import Organization
from models.terminal import Terminal
from models.token_blocklist import TokenBlocklist
from models.user import User
from services.auth_context import (
    active_memberships_for_user,
    business_account_for,
    current_membership,
    membership_claims,
    membership_context,
)
from services.compliance import add_audit_event, compliance_readiness
from services.tax_ids import TaxIdError, normalize_branch_code, normalize_tin
from services.permissions import effective_permissions
from services.rbac import permission_required, roles_required

auth_bp = Blueprint("auth", __name__)

COMPLIANCE_FIELDS = (
    "branch_code",
    "registered_name",
    "machine_identification_number",
    "machine_serial_number",
    "software_license_number",
    "accreditation_number",
    "ptu_number",
    "accredited_supplier_name",
    "accredited_supplier_address",
    "accredited_supplier_tin",
    "accredited_supplier_branch_code",
    "software_version",
        "business_day_cutoff",
)
DATE_FIELDS = (
    "accreditation_date_issued",
    "accreditation_valid_until",
    "ptu_date_issued",
)


def _create_tokens(user, membership):
    claims = membership_claims(membership)
    return {
        "access_token": create_access_token(
            identity=str(user.id), additional_claims=claims
        ),
        "refresh_token": create_refresh_token(
            identity=str(user.id), additional_claims=claims
        ),
    }


def _revoke_token_jti(jti, token_type, user_id):
    if not jti or TokenBlocklist.query.filter_by(jti=jti).first():
        return
    db.session.add(TokenBlocklist(
        jti=jti,
        token_type=token_type,
        user_id=user_id,
        revoked_at=datetime.utcnow(),
    ))


def _user_to_dict(identity, membership=None):
    # Identity fields describe the person signed in; business fields come
    # from the organization's business account (the same row for owners).
    user = (
        business_account_for(membership.organization_id) if membership else None
    ) or identity
    result = {
        "id": identity.id,
        "email": identity.email,
        "username": identity.username,
        "display_name": identity.actor_label,
        "must_change_password": bool(identity.must_change_password),
        "permissions": effective_permissions(membership),
        "role": membership.role if membership else identity.role or "owner",
        "business_name": user.business_name,
        "registered_name": user.registered_name,
        "business_address": user.business_address,
        "tin": user.tin,
        "vat_status": user.vat_status,
        "sells_meat": user.sells_meat,
        "sells_fish": user.sells_fish,
        "sells_retail": user.sells_retail,
        "sells_veggies": user.sells_veggies,
        "onboarding_completed": user.onboarding_completed,
        "reset_counter": user.reset_counter or 0,
    }
    for field in COMPLIANCE_FIELDS:
        result[field] = getattr(user, field)
    for field in DATE_FIELDS:
        value = getattr(user, field)
        result[field] = value.isoformat() if value else None
    result["compliance"] = compliance_readiness(user)
    if membership:
        result["context"] = membership_context(membership)
    return result


def _select_login_membership(user, data):
    memberships = active_memberships_for_user(user)
    if not memberships:
        return None, ({"error": "No active access context is available"}, 403)

    requested_membership_id = data.get("membership_id")
    if requested_membership_id is None and len(memberships) > 1:
        return None, ({
            "requires_context_selection": True,
            "contexts": [membership_context(item) for item in memberships],
        }, 200)

    if requested_membership_id is None:
        membership = memberships[0]
    else:
        try:
            requested_membership_id = int(requested_membership_id)
        except (TypeError, ValueError):
            return None, ({"error": "membership_id must be an integer"}, 400)
        membership = next(
            (item for item in memberships if item.id == requested_membership_id),
            None,
        )
        if membership is None:
            return None, ({"error": "Selected access context is unavailable"}, 403)

    requested_branch_id = data.get("branch_id")
    if requested_branch_id is not None:
        try:
            requested_branch_id = int(requested_branch_id)
        except (TypeError, ValueError):
            return None, ({"error": "branch_id must be an integer"}, 400)
        if requested_branch_id != membership.branch_id:
            return None, ({"error": "Selected branch is outside this membership"}, 403)

    return membership, None

def _password_errors(password):
    password = password or ""
    errors = []
    if len(password) < 8:
        errors.append("at least 8 characters")
    if not any(char.isupper() for char in password):
        errors.append("one uppercase letter")
    if not any(char.isdigit() for char in password):
        errors.append("one number")
    if not any(not char.isalnum() for char in password):
        errors.append("one special character")
    return errors


def _send_password_reset_email(to_email: str, otp: str) -> bool:
    host = os.getenv("SMTP_HOST")
    username = os.getenv("SMTP_USERNAME")
    password = os.getenv("SMTP_PASSWORD")
    sender = os.getenv("SMTP_FROM") or username
    port = int(os.getenv("SMTP_PORT", "587"))
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    if not host or not username or not password or not sender:
        return False

    message = EmailMessage()
    message["Subject"] = "Your UpScale POS password reset code"
    message["From"] = sender
    message["To"] = to_email
    message.set_content(
        "Use this one-time code to reset your UpScale POS password.\n\n"
        f"Code: {otp}\n\n"
        "This code expires in 10 minutes. If you did not request this, you can ignore this email."
    )

    with smtplib.SMTP(host, port, timeout=20) as smtp:
        if use_tls:
            smtp.starttls()
        smtp.login(username, password)
        smtp.send_message(message)
    return True


@auth_bp.route("/password-reset/request", methods=["POST"])
def request_password_reset():
    data = request.get_json() or {}
    email = (data.get("email") or "").strip().lower()
    if not email:
        return jsonify({"error": "Email is required"}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({"message": "If the email exists, a reset code has been sent."}), 200

    otp = f"{random.SystemRandom().randint(0, 999999):06d}"
    user.password_reset_otp_hash = generate_password_hash(otp)
    user.password_reset_expires_at = datetime.utcnow() + timedelta(minutes=10)
    db.session.commit()

    try:
        sent = _send_password_reset_email(user.email, otp)
    except Exception:
        sent = False

    if not sent:
        return jsonify({"error": "Password reset email is not configured. Contact the system administrator."}), 503

    return jsonify({"message": "If the email exists, a reset code has been sent."}), 200


@auth_bp.route("/password-reset/confirm", methods=["POST"])
def confirm_password_reset():
    data = request.get_json() or {}
    email = (data.get("email") or "").strip().lower()
    otp = (data.get("otp") or "").strip()
    new_password = data.get("new_password") or ""

    if not email or not otp or not new_password:
        return jsonify({"error": "Email, code, and new password are required"}), 400

    password_errors = _password_errors(new_password)
    if password_errors:
        return jsonify({"error": f"New password must include {', '.join(password_errors)}"}), 400

    user = User.query.filter_by(email=email).first()
    if (
        not user
        or not user.password_reset_otp_hash
        or not user.password_reset_expires_at
        or user.password_reset_expires_at < datetime.utcnow()
        or not check_password_hash(user.password_reset_otp_hash, otp)
    ):
        return jsonify({"error": "Invalid or expired reset code"}), 400

    user.password_hash = generate_password_hash(new_password)
    user.password_reset_otp_hash = None
    user.password_reset_expires_at = None
    add_audit_event(
        user_id=user.id,
        entity_type="security",
        entity_id=user.id,
        action="password_reset",
        actor=user.actor_label,
        after={"reset": True},
    )
    db.session.commit()
    return jsonify({"message": "Password reset successful"}), 200


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json() or {}

    required = ["email", "password", "business_name"]
    if not all(field in data and data[field] for field in required):
        return jsonify({"error": "Missing required fields"}), 400

    if User.query.filter_by(email=data["email"]).first():
        return jsonify({"error": "Email already registered"}), 409

    password_errors = _password_errors(data["password"])
    if password_errors:
        return jsonify({
            "error": f"Password must include {', '.join(password_errors)}"
        }), 400

    try:
        registration_tin = normalize_tin(data.get("tin"))
    except TaxIdError as exc:
        return jsonify({"error": str(exc)}), 400

    user = User(
        email=data["email"],
        password_hash=generate_password_hash(data["password"]),
        role="owner",
        business_name=data["business_name"],
        registered_name=data.get("registered_name") or data["business_name"],
        business_address=data.get("business_address"),
        tin=registration_tin,
        vat_status=data.get("vat_status", "non_vat"),
    )
    db.session.add(user)
    db.session.flush()

    organization = Organization(
        slug=f"organization-{user.id}",
        display_name=user.business_name,
        legal_name=user.registered_name,
        tax_identifier=user.tin,
    )
    organization.account_user_id = user.id
    db.session.add(organization)
    db.session.flush()
    branch = Branch(
        organization_id=organization.id,
        code="MAIN",
        name="Main Branch",
        address=user.business_address,
        business_day_cutoff=user.business_day_cutoff or "00:00",
    )
    db.session.add(branch)
    db.session.flush()
    membership = Membership(
        organization_id=organization.id,
        user_id=user.id,
        role="owner",
        status="active",
    )
    terminal = Terminal(
        organization_id=organization.id,
        branch_id=branch.id,
        code="POS-001",
        name="Default POS Terminal",
    )
    db.session.add_all([membership, terminal])
    db.session.flush()
    db.session.add(MachineRegistration(
        organization_id=organization.id,
        branch_id=branch.id,
        terminal_id=terminal.id,
        registration_type="software",
        status="draft",
    ))
    add_audit_event(
        user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        action="register",
        actor=user.actor_label,
        membership=membership,
        after={"email": user.email, "business_name": user.business_name},
    )
    db.session.commit()

    tokens = _create_tokens(user, membership)
    add_audit_event(
        user_id=user.id,
        entity_type="session",
        entity_id=user.id,
        action="login",
        actor=user.actor_label,
        terminal_id=user.machine_identification_number,
        membership=membership,
        after={"result": "success"},
    )
    db.session.commit()
    return jsonify({
        **tokens,
        "user": _user_to_dict(user, membership)
    }), 201


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json() or {}

    identifier = (data.get("email") or data.get("username") or "").strip()
    user = None
    if identifier:
        user = (
            User.query.filter(
                or_(
                    func.lower(User.email) == identifier.lower(),
                    func.lower(User.username) == identifier.lower(),
                )
            )
            .populate_existing()
            .first()
        )
    if (
        not user
        or user.status != "active"
        or not check_password_hash(user.password_hash, data.get("password", ""))
    ):
        return jsonify({"error": "Invalid username/email or password"}), 401

    membership, selection_response = _select_login_membership(user, data)
    if selection_response:
        body, status = selection_response
        return jsonify(body), status

    tokens = _create_tokens(user, membership)
    add_audit_event(
        user_id=user.id,
        entity_type="session",
        entity_id=user.id,
        action="login",
        actor=user.actor_label,
        terminal_id=user.machine_identification_number,
        membership=membership,
        after={"result": "success"},
    )
    db.session.commit()
    return jsonify({
        **tokens,
        "user": _user_to_dict(user, membership)
    }), 200


PIN_MAX_ATTEMPTS = 5
PIN_LOCKOUT = timedelta(minutes=15)


@auth_bp.route("/pin-switch", methods=["POST"])
@jwt_required()
def pin_switch():
    """Hand a signed-in terminal to another member of the same organization.

    The requester must already be signed in; the PIN only selects which
    colleague takes over, so each sale and void is recorded under the right
    person without typing a full password at the counter. Five wrong PINs
    lock that member's PIN for 15 minutes.
    """
    current = current_membership()
    data = request.get_json() or {}
    identifier = (data.get("username") or "").strip().lower()
    pin = str(data.get("pin") or "")
    generic_error = ({"error": "Invalid username or PIN"}, 401)

    target_user = None
    if identifier:
        target_user = User.query.filter(
            or_(
                func.lower(User.username) == identifier,
                func.lower(User.email) == identifier,
            )
        ).first()
    if not target_user or target_user.status != "active":
        return jsonify(generic_error[0]), generic_error[1]

    target = (
        Membership.query
        .filter_by(
            user_id=target_user.id,
            organization_id=current.organization_id,
            status="active",
        )
        .order_by(Membership.id)
        .first()
    )
    if not target or not target.pin_hash:
        return jsonify(generic_error[0]), generic_error[1]

    now = datetime.now(timezone.utc)
    locked_until = target.pin_locked_until
    if locked_until and locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    if locked_until and locked_until > now:
        return jsonify({
            "error": "Too many wrong PINs. Try again later or sign in with a password."
        }), 429

    if not check_password_hash(target.pin_hash, pin):
        target.pin_failed_attempts = (target.pin_failed_attempts or 0) + 1
        if target.pin_failed_attempts >= PIN_MAX_ATTEMPTS:
            target.pin_failed_attempts = 0
            target.pin_locked_until = now + PIN_LOCKOUT
        db.session.commit()
        return jsonify(generic_error[0]), generic_error[1]

    target.pin_failed_attempts = 0
    target.pin_locked_until = None
    if target.branch_id is not None and target.branch_id != current.branch_id and current.branch_id is not None:
        return jsonify({"error": "That person is assigned to a different branch"}), 403

    tokens = _create_tokens(target_user, target)
    add_audit_event(
        user_id=target_user.id,
        entity_type="session",
        entity_id=target_user.id,
        action="pin_switch",
        actor=target_user.actor_label,
        membership=target,
        after={"from_membership_id": current.id, "result": "success"},
    )
    db.session.commit()
    return jsonify({**tokens, "user": _user_to_dict(target_user, target)}), 200


@auth_bp.route("/refresh", methods=["POST"])
@jwt_required(refresh=True)
def refresh():
    user_id = get_jwt_identity()
    membership = current_membership()
    return jsonify({
        "access_token": create_access_token(
            identity=str(user_id), additional_claims=membership_claims(membership)
        ),
    }), 200


@auth_bp.route("/logout", methods=["POST"])
@jwt_required()
def logout():
    user_id = int(get_jwt_identity())
    current_token = get_jwt()
    _revoke_token_jti(current_token.get("jti"), current_token.get("type") or "access", user_id)

    data = request.get_json(silent=True) or {}
    refresh_token = data.get("refresh_token")
    if refresh_token:
        try:
            refresh_payload = decode_token(refresh_token)
            if str(refresh_payload.get("sub")) == str(user_id):
                _revoke_token_jti(refresh_payload.get("jti"), refresh_payload.get("type") or "refresh", user_id)
        except Exception:
            pass

    db.session.commit()
    return jsonify({"message": "Logged out"}), 200


@auth_bp.route("/logout-all", methods=["POST"])
@jwt_required()
@permission_required("settings.manage")
def logout_all():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    user.tokens_revoked_before = datetime.utcnow()
    add_audit_event(
        user_id=user.id,
        entity_type="session",
        entity_id=user.id,
        action="logout_all",
        actor=user.actor_label,
        terminal_id=user.machine_identification_number,
        after={"tokens_revoked_before": user.tokens_revoked_before},
    )
    db.session.commit()
    return jsonify({"message": "All sessions logged out"}), 200


@auth_bp.route("/onboarding", methods=["POST"])
@jwt_required()
def complete_onboarding():
    """Called after the 'what do you sell?' popup on first login."""
    membership = current_membership()
    if membership.role != "owner":
        return jsonify({"error": "Insufficient permissions"}), 403
    user = business_account_for(membership.organization_id)

    data = request.get_json() or {}
    user.sells_meat = data.get("sells_meat", False)
    user.sells_fish = data.get("sells_fish", False)
    user.sells_retail = data.get("sells_retail", False)
    user.sells_veggies = data.get("sells_veggies", False)
    if not any((user.sells_meat, user.sells_fish, user.sells_retail, user.sells_veggies)):
        return jsonify({"error": "Select at least one product type"}), 400
    user.onboarding_completed = True

    add_audit_event(
        user_id=user.id,
        entity_type="settings",
        entity_id=user.id,
        action="onboarding",
        actor=user.actor_label,
        after={
            "sells_meat": user.sells_meat,
            "sells_fish": user.sells_fish,
            "sells_retail": user.sells_retail,
            "sells_veggies": user.sells_veggies,
        },
    )
    db.session.commit()
    return jsonify({"message": "Onboarding completed"}), 200


@auth_bp.route("/verify-password", methods=["POST"])
@jwt_required()
def verify_password():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    data = request.get_json() or {}

    if not user or not check_password_hash(user.password_hash, data.get("password", "")):
        return jsonify({"error": "Incorrect password"}), 401

    return jsonify({"valid": True}), 200


@auth_bp.route("/change-password", methods=["POST"])
@jwt_required()
def change_password():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    data = request.get_json() or {}

    if not user or not check_password_hash(user.password_hash, data.get("current_password", "")):
        return jsonify({"error": "Current password is incorrect"}), 401

    new_password = data.get("new_password", "")
    password_errors = _password_errors(new_password)
    if password_errors:
        return jsonify({
            "error": f"New password must include {', '.join(password_errors)}"
        }), 400

    if check_password_hash(user.password_hash, new_password):
        return jsonify({"error": "New password must be different from the current password"}), 400

    user.password_hash = generate_password_hash(new_password)
    user.must_change_password = False
    add_audit_event(
        user_id=user.id,
        entity_type="security",
        entity_id=user.id,
        action="change_password",
        actor=user.actor_label,
        terminal_id=user.machine_identification_number,
        after={"changed": True},
    )
    db.session.commit()
    return jsonify({"message": "Password changed"}), 200


@auth_bp.route("/me", methods=["GET"])
@jwt_required()
def get_current_user():
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    return jsonify(_user_to_dict(user, current_membership())), 200


DISPLAY_NAME_MAX = 150


@auth_bp.route("/me/profile", methods=["PUT"])
@jwt_required()
def update_own_profile():
    """Anyone signed in may set the name shown on their shifts, sales and log entries."""
    identity = db.session.get(User, int(get_jwt_identity()))
    membership = current_membership()
    data = request.get_json() or {}

    name = " ".join(str(data.get("display_name") or "").split())
    if not name:
        return jsonify({"error": "Name is required"}), 400
    if len(name) > DISPLAY_NAME_MAX:
        return jsonify({"error": f"Name must be {DISPLAY_NAME_MAX} characters or fewer"}), 400

    before = identity.actor_label
    if name != identity.display_name:
        identity.display_name = name
        business = business_account_for(membership.organization_id) if membership else identity
        add_audit_event(
            user_id=business.id,
            entity_type="user",
            entity_id=identity.id,
            action="update_profile",
            actor=identity.actor_label,
            before={"display_name": before},
            after={"display_name": name},
        )
        db.session.commit()

    return jsonify(_user_to_dict(identity, membership)), 200


@auth_bp.route("/me", methods=["PUT"])
@jwt_required()
@permission_required("settings.manage")
def update_current_user():
    identity = db.session.get(User, int(get_jwt_identity()))
    membership = current_membership()
    user = business_account_for(membership.organization_id)
    data = request.get_json() or {}

    if "business_name" in data:
        if not data["business_name"]:
            return jsonify({"error": "Business name is required"}), 400
        user.business_name = data["business_name"]

    before = _user_to_dict(identity, membership)

    for field in ["business_address", "tin", "vat_status", *COMPLIANCE_FIELDS]:
        if field in data:
            setattr(user, field, data[field] or None)

    for field in DATE_FIELDS:
        if field in data:
            try:
                setattr(
                    user,
                    field,
                    datetime.strptime(data[field], "%Y-%m-%d").date()
                    if data[field]
                    else None,
                )
            except (TypeError, ValueError):
                return jsonify({"error": f"{field} must use YYYY-MM-DD format"}), 400

    if "vat_status" in data and data["vat_status"] not in ("vat", "non_vat"):
        return jsonify({"error": "vat_status must be 'vat' or 'non_vat'"}), 400
    try:
        user.tin = normalize_tin(user.tin)
        user.accredited_supplier_tin = normalize_tin(
            user.accredited_supplier_tin, label="Supplier TIN"
        )
        user.branch_code = normalize_branch_code(user.branch_code)
        user.accredited_supplier_branch_code = normalize_branch_code(
            user.accredited_supplier_branch_code, label="Supplier branch code"
        )
    except TaxIdError as exc:
        db.session.rollback()
        return jsonify({"error": str(exc)}), 400
    if user.business_day_cutoff:
        try:
            datetime.strptime(user.business_day_cutoff, "%H:%M")
        except ValueError:
            return jsonify({"error": "business_day_cutoff must use HH:MM format"}), 400

    if any(field in data for field in ("sells_meat", "sells_fish", "sells_retail", "sells_veggies")):
        sells_meat = data.get("sells_meat", user.sells_meat)
        sells_fish = data.get("sells_fish", user.sells_fish)
        sells_retail = data.get("sells_retail", user.sells_retail)
        sells_veggies = data.get("sells_veggies", user.sells_veggies)
        if not any((sells_meat, sells_fish, sells_retail, sells_veggies)):
            return jsonify({"error": "At least one product type must be selected"}), 400
        user.sells_meat = sells_meat
        user.sells_fish = sells_fish
        user.sells_retail = sells_retail
        user.sells_veggies = sells_veggies

    after = _user_to_dict(identity, membership)
    add_audit_event(
        user_id=user.id,
        entity_type="settings",
        entity_id=user.id,
        action="update",
        actor=identity.actor_label,
        terminal_id=user.machine_identification_number,
        before=before,
        after=after,
    )
    db.session.commit()

    return jsonify(_user_to_dict(identity, membership)), 200
