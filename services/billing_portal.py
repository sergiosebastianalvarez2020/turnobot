"""Contrato de lectura de cobros para el futuro portal comercial A-15.8.

Este adaptador construye una respuesta de allowlist desde los servicios de
cobros. No autoriza escrituras y nunca devuelve identificadores ni datos de los
operadores de plataforma.
"""

from __future__ import annotations

from typing import Any


def _keep(source: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: source[field] for field in fields if field in source}


def _safe_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    snapshot = receipt.get("snapshot") or {}
    business = snapshot.get("business") or {}
    payment = snapshot.get("payment") or {}
    return {
        **_keep(
            receipt,
            (
                "receipt_code",
                "issued_at",
                "snapshot_sha256_short",
                "state",
                "state_label",
                "is_valid",
            ),
        ),
        "snapshot": {
            "legend": snapshot.get("legend", ""),
            "business": _keep(business, ("name", "slug")),
            "payment": _keep(
                payment,
                (
                    "id",
                    "currency",
                    "amount_cents",
                    "paid_at",
                    "method",
                    "method_label",
                    "external_reference",
                    "confirmation_mode_label",
                ),
            ),
            "allocations": [
                _keep(
                    allocation,
                    (
                        "charge_id",
                        "charge_type",
                        "amount_cents",
                        "amount_formatted",
                        "charge_due_at",
                        "charge_period_start",
                        "charge_period_end",
                    ),
                )
                for allocation in snapshot.get("allocations", [])
            ],
            "allocated_cents": int(snapshot.get("allocated_cents") or 0),
            "credit_cents": int(snapshot.get("credit_cents") or 0),
        },
    }


def get_business_portal_billing_contract(business_id: int, as_of: Any = None) -> dict[str, Any]:
    """Devuelve deuda, contrato y constancias propias sin datos de operadores.

    La capa web de A-15.8 debe autorizar al usuario y fijar `business_id` desde
    su sesión tenant, nunca desde un parámetro confiado del cliente.
    """
    from services import billing
    from services import subscriptions as subscriptions_service

    summary = billing.get_business_billing_summary(business_id, as_of=as_of)
    contract = subscriptions_service.get_billing_contract(business_id)
    charges = billing.list_charges({"business_id": business_id})
    payments = billing.list_payments(
        {"business_id": business_id, "status": "confirmed", "limit": 100}
    )
    safe_charges = [
        _keep(
            charge,
            (
                "id",
                "charge_type",
                "charge_type_label",
                "status",
                "status_label",
                "amount_cents",
                "amount_formatted",
                "paid_applied_cents",
                "paid_applied_formatted",
                "written_off_cents",
                "written_off_formatted",
                "outstanding_cents",
                "outstanding_formatted",
                "due_at",
                "is_overdue",
                "overdue_label",
                "period_start",
                "period_end",
                "plan_name_snapshot",
                "billing_period",
            ),
        )
        for charge in charges
    ]
    safe_payments = []
    for payment in payments:
        receipt = billing.get_payment_receipt(int(payment["id"]))
        safe_payments.append(
            {
                **_keep(
                    payment,
                    (
                        "id",
                        "status",
                        "status_label",
                        "currency",
                        "amount_cents",
                        "amount_formatted",
                        "paid_at",
                        "method",
                        "method_label",
                        "external_reference",
                        "allocated_cents",
                        "allocated_formatted",
                        "credit_cents",
                        "credit_formatted",
                    ),
                ),
                "receipt": _safe_receipt(receipt) if receipt else None,
            }
        )
    safe_summary = _keep(
        summary,
        (
            "business_id",
            "currency",
            "basis",
            "as_of",
            "generated_at",
            "total_charged_cents",
            "money_received_cents",
            "applied_to_charges_cents",
            "written_off_cents",
            "outstanding_cents",
            "overdue_cents",
            "not_due_cents",
            "credit_cents",
            "voided_charges_cents",
            "voided_payments_cents",
            "next_due_at",
        ),
    )
    safe_contract = _keep(
        contract or {},
        (
            "next_charge_cents",
            "plan_code",
            "plan_name",
            "version_number",
            "commercial_status",
            "operational_status",
            "currency",
            "billing_period",
            "effective_price_cents",
            "effective_setup_fee_cents",
            "current_period_start",
            "current_period_end",
            "next_billing_at",
            "trial_ends_at",
            "trial_days",
            "trial_starts_at",
            "renewal_count",
        ),
    )
    return {
        "business_id": int(business_id),
        "currency": billing.CURRENCY,
        "generated_at": summary.get("generated_at"),
        "summary": safe_summary,
        "subscription": safe_contract,
        "charges": safe_charges,
        "payments": safe_payments,
        "read_only": True,
    }
