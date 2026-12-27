from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy import case, func, or_

from models.db import db
from models.invoice import Invoice
from models.cashier_shift import CashierShift
from models.membership import Membership
from models.sales_document import ReturnDocument, VoidDocument
from models.terminal import Terminal
from models.branch_product import BranchProduct
from models.product import Product
from models.user import User
from services.business_time import (
    PHILIPPINE_TZ,
    business_day_utc_bounds,
    business_now,
    business_today,
    local_interval_to_utc,
    to_business_iso,
)
from services.auth_context import current_membership, acting_user, business_account_id, request_get
from services.discounts import statutory_discount_label
from services.permissions import has_permission
from services.rbac import permission_required
from services.tenant_scope import TenantScopeError, resolve_branch_id


dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("pos", "invoices", "reports")
def get_dashboard():
    user_id = business_account_id()
    user = User.query.get(user_id)
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(request.args.get("branch_id"), required=False)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    today = business_today(user.business_day_cutoff)
    start_today, end_today = business_day_utc_bounds(today, user.business_day_cutoff)

    today_invoices = Invoice.query.filter(
        Invoice.organization_id == membership.organization_id,
        Invoice.status == "active",
        Invoice.date_time >= start_today,
        Invoice.date_time <= end_today,
    ).all()

    if branch_id is not None:
        today_invoices = [invoice for invoice in today_invoices if invoice.branch_id == branch_id]
    today_sales = sum((invoice.total_amount for invoice in today_invoices), Decimal("0"))

    def scoped(query, model):
        query = query.filter(model.organization_id == membership.organization_id)
        return query.filter(model.branch_id == branch_id) if branch_id is not None else query

    yesterday_start, yesterday_end = business_day_utc_bounds(
        today - timedelta(days=1), user.business_day_cutoff
    )
    yesterday_sales = scoped(Invoice.query, Invoice).filter(
        Invoice.status == "active",
        Invoice.date_time >= yesterday_start,
        Invoice.date_time <= yesterday_end,
    ).with_entities(func.coalesce(func.sum(Invoice.total_amount), 0)).scalar()

    # Void and return slips issued today, the same slips the Z-Reading counts.
    voids = scoped(VoidDocument.query, VoidDocument).filter(
        VoidDocument.created_at >= start_today, VoidDocument.created_at <= end_today,
    ).with_entities(func.count(VoidDocument.id), func.coalesce(func.sum(VoidDocument.amount), 0)).one()
    refunds = scoped(ReturnDocument.query, ReturnDocument).filter(
        ReturnDocument.created_at >= start_today, ReturnDocument.created_at <= end_today,
    ).with_entities(
        func.count(ReturnDocument.id), func.coalesce(func.sum(ReturnDocument.refund_amount), 0)
    ).one()

    discounts_by_type = {}
    for invoice in today_invoices:
        if invoice.discount_type and invoice.discount_amount:
            label = statutory_discount_label(invoice.discount_type) or invoice.discount_type
            entry = discounts_by_type.setdefault(label, {"label": label, "count": 0, "amount": Decimal("0")})
            entry["count"] += 1
            entry["amount"] += invoice.discount_amount

    low_stock_query = (
        db.session.query(Product, BranchProduct)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.organization_id == membership.organization_id,
            BranchProduct.is_archived.is_(False),
            BranchProduct.is_active.is_(True),
            # Same rule as the Inventory page: out of stock, or at or under its low alert.
            or_(
                BranchProduct.stock_quantity <= 0,
                (BranchProduct.low_stock_threshold > 0)
                & (BranchProduct.stock_quantity <= BranchProduct.low_stock_threshold),
            ),
        )
    )
    if branch_id is not None:
        low_stock_query = low_stock_query.filter(BranchProduct.branch_id == branch_id)
    low_stock_products = low_stock_query.order_by(BranchProduct.stock_quantity.asc()).limit(10).all()
    out_of_stock_count, low_stock_count = low_stock_query.with_entities(
        func.coalesce(func.sum(case((BranchProduct.stock_quantity <= 0, 1), else_=0)), 0),
        func.coalesce(func.sum(case((BranchProduct.stock_quantity > 0, 1), else_=0)), 0),
    ).one()
    out_of_stock_count, low_stock_count = int(out_of_stock_count), int(low_stock_count)

    recent_query = Invoice.query.filter_by(organization_id=membership.organization_id)
    if branch_id is not None:
        recent_query = recent_query.filter_by(branch_id=branch_id)
    recent_invoices = recent_query.order_by(Invoice.date_time.desc()).limit(10).all()

    range_name = request.args.get("range", "days")
    chart = []
    if range_name == "hours":
        current_hour = business_now().replace(minute=0, second=0, microsecond=0)
        buckets = [
            (current_hour - timedelta(hours=offset), timedelta(hours=1), "%H:00")
            for offset in range(11, -1, -1)
        ]
    elif range_name == "months":
        buckets = []
        cursor = today.replace(day=1)
        for offset in range(11, -1, -1):
            month_index = cursor.year * 12 + cursor.month - 1 - offset
            month_start = date(month_index // 12, month_index % 12 + 1, 1)
            next_index = month_index + 1
            next_month = date(next_index // 12, next_index % 12 + 1, 1)
            buckets.append((
                datetime.combine(month_start, datetime.min.time(), tzinfo=PHILIPPINE_TZ),
                datetime.combine(next_month, datetime.min.time(), tzinfo=PHILIPPINE_TZ) - datetime.combine(month_start, datetime.min.time(), tzinfo=PHILIPPINE_TZ),
                "%b %Y",
            ))
    else:
        range_name = "days"
        buckets = [
            (
                datetime.combine(today - timedelta(days=offset), datetime.min.time(), tzinfo=PHILIPPINE_TZ),
                timedelta(days=1),
                "%a",
            )
            for offset in range(6, -1, -1)
        ]

    # One query for every bar: a count and a sum per bucket.
    intervals = []
    columns = []
    for bucket_start, duration, _label_format in buckets:
        query_start, query_end = local_interval_to_utc(bucket_start, bucket_start + duration)
        intervals.append((query_start, query_end))
        in_bucket = (Invoice.date_time >= query_start) & (Invoice.date_time < query_end)
        columns.append(func.coalesce(func.sum(case((in_bucket, 1), else_=0)), 0))
        columns.append(func.coalesce(func.sum(case((in_bucket, Invoice.total_amount), else_=0)), 0))
    bucket_values = scoped(Invoice.query, Invoice).filter(
        Invoice.status == "active",
        Invoice.date_time >= min(start for start, _end in intervals),
        Invoice.date_time < max(end for _start, end in intervals),
    ).with_entities(*columns).one()
    for index, (bucket_start, _duration, label_format) in enumerate(buckets):
        count = bucket_values[index * 2]
        total = bucket_values[index * 2 + 1]
        chart.append({
            "label": bucket_start.strftime(label_format),
            "start": bucket_start.strftime("%Y-%m-%d %H:%M:%S"),
            "total": float(total or 0),
            "count": int(count or 0),
        })

    payload_extra = {}
    # What should be in each open drawer. Only for people who may close shifts:
    # cashiers count their drawer blind.
    if has_permission(membership, "shifts"):
        from routes.cashier_shifts import drawer_expected_cash, drawer_figures_for

        drawers = []
        open_shifts = scoped(CashierShift.query, CashierShift).filter(
            CashierShift.status == "open"
        ).order_by(CashierShift.terminal_id).all()
        figures = drawer_figures_for(open_shifts)
        for shift in open_shifts:
            terminal = request_get(Terminal, shift.terminal_id)
            cashier = request_get(Membership, shift.cashier_membership_id) if shift.cashier_membership_id else None
            drawers.append({
                "shift_id": shift.id,
                "terminal_code": terminal.code if terminal else None,
                "terminal_name": terminal.name if terminal else None,
                "cashier_name": cashier.user.actor_label if cashier and cashier.user else None,
                "expected_cash": float(drawer_expected_cash(shift, figures[shift.id])),
            })
        payload_extra["drawer_cash"] = {
            "total": round(sum(d["expected_cash"] for d in drawers), 2),
            "open_shifts": drawers,
        }

    return jsonify({
        "today_sales": float(today_sales),
        "transaction_count": len(today_invoices),
        "yesterday_sales": float(yesterday_sales),
        "voids_today": {"count": voids[0], "amount": float(voids[1])},
        "refunds_today": {"count": refunds[0], "amount": float(refunds[1])},
        "discounts_today": {
            "count": sum(entry["count"] for entry in discounts_by_type.values()),
            "amount": float(sum((entry["amount"] for entry in discounts_by_type.values()), Decimal("0"))),
            "by_type": [
                {**entry, "amount": float(entry["amount"])}
                for entry in sorted(discounts_by_type.values(), key=lambda e: -e["amount"])
            ],
        },
        "business_date": today.isoformat(),
        "low_stock_count": low_stock_count,
        "out_of_stock_count": out_of_stock_count,
        "sync_status": "not_configured",
        "recent_transactions": [
            {
                "id": invoice.id,
                "invoice_number": invoice.invoice_number,
                "display_invoice_number": invoice.display_number,
                "date_time": to_business_iso(invoice.date_time),
                "total_amount": float(invoice.total_amount),
                "status": invoice.status,
            }
            for invoice in recent_invoices
        ],
        "low_stock_products": [
            {
                "id": product.id,
                "name": product.name,
                "stock_quantity": float(branch_product.stock_quantity),
                "low_stock_threshold": float(branch_product.low_stock_threshold),
                "status": "out" if branch_product.stock_quantity <= 0 else "low",
                "unit": product.unit,
            }
            for product, branch_product in low_stock_products
        ],
        "sales_range": range_name,
        "sales_series": chart,
        **payload_extra,
    }), 200
