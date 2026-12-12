"""Explicit owner provisioning and restricted runtime connections for one synthetic schema."""
from argparse import ArgumentParser
from contextlib import closing
import os
import re

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


class RuntimeRoleError(RuntimeError):
    """The supplied identity or effective grants do not meet the runtime contract."""


# Read-only reference data; absent entries receive no runtime access.
READ_TABLES = frozenset({"projects", "project_members", "material_requests", "material_revisions",
                         "project_tasks", "task_events", "material_events", "material_commands", "sandbox_credentials", "sandbox_sessions",
                         "technical_dossiers", "technical_revisions", "technical_events",
                         "boq_work_items", "boq_baselines", "boq_lines",
                         "schedule_revisions", "schedule_items", "schedule_dates", "schedule_dependencies",
                         "diary_days", "diary_revisions", "diary_labor", "diary_materials", "diary_events",
                         "quantity_measurements", "quantity_events",
                         "counterparty_organizations", "project_counterparties", "counterparty_contacts",
                         "agreements", "agreement_lines", "agreement_line_versions",
                         "counterparty_commands",
                         "supply_allowances", "supply_allowance_versions", "purchase_orders",
                         "purchase_order_lines", "supply_commands",
                         "stock_sites", "delivery_receipts", "delivery_receipt_lines",
                         "stock_movements", "stock_balances", "stock_commands",
                         "site_attendance", "attendance_commands",
                         "certification_bases", "certification_allocations",
                         "certification_certificates", "certification_exceptions",
                         "certification_commands", "measurement_replacements",
                         "certification_debits", "certification_debit_assignments",
                         "payment_claims", "claim_revisions",
                         "claim_certificate_links", "claim_decisions", "advances", "settlements",
                         "settlement_advance_applications", "commercial_commands",
                         "payables", "payment_evidence", "payable_allocations",
                         "payable_adjustments", "budget_lines", "budget_line_versions"})
TABLES = READ_TABLES | {"workspaces", "accounts", "schema_migrations"}
INSERT_COLUMNS = {
    "boq_work_items": ("workspace_id", "project_id", "id", "code", "unit"),
    "boq_baselines": ("workspace_id", "project_id", "version", "previous_version", "row_count",
                      "total_vnd", "actor_id", "command_key", "fingerprint"),
    "boq_lines": ("workspace_id", "project_id", "version", "row_count", "position", "work_item_id",
                  "parent_id", "name", "unit", "quantity", "rate_vnd"),
    "schedule_revisions": ("workspace_id", "project_id", "revision", "previous_revision", "boq_version",
                           "item_count", "actor_id", "command_key", "fingerprint"),
    "schedule_items": ("workspace_id", "project_id", "id", "position", "boq_version", "item_count", "title",
                       "kind", "boq_item_id", "predecessor_count"),
    "schedule_dates": ("workspace_id", "project_id", "revision", "item_id", "start_on", "finish_on"),
    "schedule_dependencies": ("workspace_id", "project_id", "item_id", "position", "predecessor_count",
                              "predecessor_id"),
    "diary_days": ("workspace_id", "project_id", "diary_date", "author_id", "state", "version", "revision"),
    "diary_revisions": ("workspace_id", "project_id", "diary_date", "revision", "schedule_revision",
                        "schedule_item_id", "boq_version", "boq_item_id", "crew", "work_done", "weather",
                        "temperature_c", "conditions_note", "labor_count", "material_count", "author_id"),
    "diary_labor": ("workspace_id", "project_id", "diary_date", "revision", "position", "labor_count",
                    "trade", "workers", "hours"),
    "diary_materials": ("workspace_id", "project_id", "diary_date", "revision", "position", "material_count",
                        "name", "unit", "quantity"),
    "diary_events": ("workspace_id", "project_id", "diary_date", "version", "revision", "action",
                     "previous_state", "state", "actor_id", "reason", "command_key", "fingerprint"),
    "quantity_measurements": ("workspace_id", "project_id", "id", "version", "diary_date",
                              "diary_revision", "boq_version", "boq_item_id", "unit", "quantity",
                              "direction", "crew", "location", "evidence", "state", "uom_matches",
                              "author_id", "recorded_by", "reason", "supersedes_version"),
    "quantity_events": ("workspace_id", "project_id", "measurement_id", "event_version",
                        "measurement_version", "action", "previous_state", "state", "actor_id",
                        "reason", "command_key", "fingerprint"),
    "counterparty_organizations": ("workspace_id", "id", "name", "tax_code", "created_by"),
    "project_counterparties": ("workspace_id", "project_id", "id", "organization_id", "role",
                               "created_by"),
    "counterparty_contacts": ("workspace_id", "project_id", "counterparty_id", "id", "name",
                              "position", "phone", "email", "created_by"),
    "agreements": ("workspace_id", "project_id", "id", "counterparty_id", "kind", "code",
                   "title", "created_by"),
    "agreement_lines": ("workspace_id", "project_id", "agreement_id", "id", "created_by"),
    "agreement_line_versions": ("workspace_id", "project_id", "agreement_id", "line_id",
                                "version", "supersedes_version", "boq_version", "boq_item_id",
                                "unit", "quantity", "rate_vnd", "reason", "actor_id"),
    "counterparty_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                              "fingerprint", "result"),
    "supply_allowances": ("workspace_id", "project_id", "id", "created_by"),
    "supply_allowance_versions": ("workspace_id", "project_id", "allowance_id", "version",
                                  "supersedes_version", "boq_version", "boq_item_id", "unit",
                                  "limit_quantity", "reason", "actor_id", "status", "proposed_by"),
    "purchase_orders": ("workspace_id", "project_id", "id", "supplier_id", "code", "state",
                        "version", "created_by", "issued_by", "issued_at", "cancelled_by",
                        "cancelled_at", "cancel_reason"),
    "purchase_order_lines": ("workspace_id", "project_id", "order_id", "id", "position",
                             "boq_version", "boq_item_id", "unit", "ordered_quantity",
                             "unit_price_vnd", "created_by"),
    "supply_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                        "fingerprint", "result"),
    "stock_sites": ("workspace_id", "project_id", "id", "code", "name", "created_by"),
    "delivery_receipts": ("workspace_id", "project_id", "id", "purchase_order_id", "site_id",
                          "code", "received_on", "created_by"),
    "delivery_receipt_lines": ("workspace_id", "project_id", "receipt_id", "id", "position",
                               "order_id", "order_line_id", "boq_version", "boq_item_id",
                               "unit", "quantity", "created_by"),
    "stock_movements": ("workspace_id", "project_id", "id", "kind", "direction", "quantity",
                        "site_id", "boq_version", "boq_item_id", "unit", "receipt_line_id",
                        "transfer_id", "reverses_movement_id", "reason", "occurred_on",
                        "actor_id"),
    "stock_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                       "fingerprint", "result"),
    "site_attendance": ("workspace_id", "project_id", "id", "business_date", "crew", "member",
                        "role", "hours", "version", "state", "supersedes_id", "reason", "actor_id"),
    "attendance_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                            "fingerprint", "result"),
    "certification_bases": ("workspace_id", "project_id", "measurement_id", "party_type",
                             "party_id", "direction", "uom", "held", "hold_reason",
                             "held_source_version", "held_at", "created_by"),
    "certification_allocations": ("workspace_id", "project_id", "id", "version",
                                   "measurement_id", "measurement_version", "party_type",
                                   "party_id", "direction", "uom", "agreement_id", "line_id",
                                   "contract_version", "quantity", "state",
                                   "supersedes_version", "reason", "actor_id"),
    "certification_certificates": ("workspace_id", "project_id", "id", "allocation_id",
                                    "allocation_version", "measurement_id", "measurement_version",
                                    "agreement_id", "line_id", "contract_version", "party_type",
                                    "party_id", "direction", "uom", "quantity", "decision",
                                    "actor_id", "evidence", "note", "command_key", "fingerprint"),
    "certification_exceptions": ("workspace_id", "project_id", "id", "measurement_id",
                                  "party_type", "party_id", "direction", "uom", "allocation_id",
                                  "accepted_quantity", "eligible_quantity", "state", "reason",
                                  "actor_id"),
    "certification_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                                "fingerprint", "result"),
    "measurement_replacements": ("workspace_id", "project_id", "predecessor_measurement_id",
                                 "successor_measurement_id", "reason", "declared_by"),
    "certification_debits": ("workspace_id", "project_id", "id", "certificate_id", "party_type",
                             "party_id", "direction", "uom", "quantity", "origin_measurement_id",
                             "origin_allocation_id"),
    "certification_debit_assignments": ("workspace_id", "project_id", "id", "debit_id",
                                        "allocation_id", "measurement_id", "party_type",
                                        "party_id", "direction", "uom", "quantity", "state",
                                        "actor_id"),
    "payment_claims": ("workspace_id", "project_id", "id", "party_type", "party_id", "created_by"),
    "claim_revisions": ("workspace_id", "project_id", "claim_id", "revision",
                        "supersedes_revision", "amount_vnd", "note", "reason", "actor_id"),
    "claim_certificate_links": ("workspace_id", "project_id", "claim_id", "revision",
                                "certificate_id", "amount_vnd"),
    "claim_decisions": ("workspace_id", "project_id", "claim_id", "revision", "seq", "action",
                        "actor_id", "reason", "command_key", "fingerprint"),
    "advances": ("workspace_id", "project_id", "id", "counterparty_id", "agreement_id",
                 "amount_vnd", "received_on", "note", "created_by"),
    "settlements": ("workspace_id", "project_id", "id", "counterparty_id", "agreement_id",
                    "amount_vnd", "settled_on", "note", "created_by"),
    "settlement_advance_applications": ("workspace_id", "project_id", "settlement_id",
                                        "advance_id", "amount_vnd", "actor_id"),
    "commercial_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                            "fingerprint", "result"),
    "payables": ("workspace_id", "project_id", "id", "claim_id", "claim_revision", "party_type",
                 "party_id", "amount_vnd", "recognized_by"),
    "payment_evidence": ("workspace_id", "project_id", "id", "counterparty_id", "amount_vnd",
                         "paid_on", "reference", "note", "verified_by"),
    "payable_allocations": ("workspace_id", "project_id", "id", "evidence_id", "payable_id",
                            "amount_vnd", "actor_id"),
    "payable_adjustments": ("workspace_id", "project_id", "id", "payable_id", "delta_vnd",
                            "reason", "actor_id", "status", "proposed_by"),
    "budget_lines": ("workspace_id", "project_id", "id", "work_item_id", "boq_version",
                     "created_by"),
    "budget_line_versions": ("workspace_id", "project_id", "budget_line_id", "version",
                             "supersedes_version", "amount_vnd", "reason", "approved_by"),
    "project_tasks": ("workspace_id","project_id","id","assignee","title","scope","acceptance","due"),
    "task_events": ("workspace_id","project_id","task_id","version","actor","command_key","fingerprint","previous_status","status"),
    "material_requests": ("workspace_id", "project_id", "id", "author_id", "state", "version", "revision"),
    "material_revisions": ("workspace_id", "project_id", "request_id", "revision", "title", "justification", "estimate_vnd"),
    "material_events": ("workspace_id", "project_id", "request_id", "version", "revision", "actor_id",
                        "previous_state", "state", "policy_version", "reason"),
    "material_commands": ("workspace_id", "project_id", "actor_id", "key", "fingerprint", "request_id", "version"),
    "sandbox_sessions": ("account_id", "token_hash", "expires_at"),
    "technical_dossiers": ("workspace_id", "project_id", "id", "author_id", "title", "category", "due", "state", "version", "revision"),
    "technical_revisions": ("workspace_id", "project_id", "dossier_id", "revision", "reference", "scope", "evidence",
                            "file_id", "file_name", "file_media_type", "file_size", "file_sha256"),
    "technical_events": ("workspace_id", "project_id", "dossier_id", "version", "revision", "author_id", "actor_id",
                         "previous_state", "state", "policy_version", "reason", "command_key", "fingerprint"),
}
UPDATE_COLUMNS = {"project_tasks": ("status","version"), "material_requests": ("state", "version", "revision"),
                  "technical_dossiers": ("state", "version", "revision"),
                  "diary_days": ("state", "version", "revision"),
                  "quantity_measurements": ("state", "released_by", "released_at", "diary_approval_version"),
                  "purchase_orders": ("state", "version", "issued_by", "issued_at", "cancelled_by",
                                      "cancelled_at", "cancel_reason"),
                  "purchase_order_lines": ("received_quantity",),
                  "supply_allowance_versions": ("status", "approved_by", "approved_at"),
                  "certification_bases": ("held", "hold_reason", "held_source_version", "held_at"),
                  "certification_allocations": ("state", "retired_at"),
                  "certification_exceptions": ("state", "resolved_at"),
                  "measurement_replacements": ("committed_at",),
                  "certification_debit_assignments": ("state", "superseded_at",),
                  "payable_adjustments": ("status", "approved_by", "approved_at"),
                  "sandbox_sessions": ("token_hash", "expires_at")}
EXPECTED_COLUMNS = {
    "workspaces": ("id",),
    "accounts": ("id",),
    "projects": ("workspace_id", "id", "name"),
    "project_members": ("workspace_id", "project_id", "account_id", "role"),
    "material_requests": ("workspace_id", "project_id", "id", "author_id", "state", "version", "revision",
                          "policy_version"),
    "material_revisions": ("workspace_id", "project_id", "request_id", "revision", "title", "justification",
                           "estimate_vnd", "submitted_at"),
    "material_events": ("workspace_id", "project_id", "request_id", "version", "revision", "actor_id",
                        "previous_state", "state", "policy_version", "reason", "occurred_at"),
    "material_commands": ("workspace_id", "project_id", "actor_id", "key", "fingerprint", "request_id", "version"),
    "sandbox_credentials": ("account_id", "login", "display_name", "salt", "verifier", "enabled"),
    "sandbox_sessions": ("account_id", "token_hash", "expires_at"),
    "project_tasks": ("workspace_id", "project_id", "id", "assignee", "title", "scope", "acceptance", "due",
                      "status", "version"),
    "task_events": ("workspace_id", "project_id", "task_id", "version", "actor", "command_key", "fingerprint",
                    "previous_status", "status", "occurred_at"),
    "technical_dossiers": ("workspace_id", "project_id", "id", "author_id", "title", "category", "due",
                           "state", "version", "revision", "policy_version"),
    "technical_revisions": ("workspace_id", "project_id", "dossier_id", "revision", "reference", "scope",
                            "evidence", "submitted_at", "file_id", "file_name", "file_media_type",
                            "file_size", "file_sha256"),
    "technical_events": ("workspace_id", "project_id", "dossier_id", "version", "revision", "author_id",
                         "actor_id", "previous_state", "state", "policy_version", "reason", "occurred_at",
                         "command_key", "fingerprint"),
    "boq_baselines": ("workspace_id", "project_id", "version", "previous_version", "row_count", "total_vnd",
                      "actor_id", "command_key", "fingerprint", "imported_at"),
    "boq_work_items": ("workspace_id", "project_id", "id", "code", "unit"),
    "boq_lines": ("workspace_id", "project_id", "version", "row_count", "position", "work_item_id",
                  "parent_id", "name", "unit", "quantity", "rate_vnd", "amount_vnd"),
    "schedule_revisions": ("workspace_id", "project_id", "revision", "previous_revision", "boq_version",
                           "item_count", "actor_id", "command_key", "fingerprint", "created_at"),
    "schedule_items": ("workspace_id", "project_id", "id", "position", "boq_version", "item_count", "title",
                       "kind", "boq_item_id", "predecessor_count", "baseline_revision"),
    "schedule_dates": ("workspace_id", "project_id", "revision", "item_id", "start_on", "finish_on"),
    "schedule_dependencies": ("workspace_id", "project_id", "item_id", "position", "predecessor_count",
                              "predecessor_id"),
    "diary_days": ("workspace_id", "project_id", "diary_date", "author_id", "state", "version", "revision",
                   "created_at"),
    "diary_revisions": ("workspace_id", "project_id", "diary_date", "revision", "schedule_revision",
                        "schedule_item_id", "boq_version", "boq_item_id", "crew", "work_done", "weather",
                        "temperature_c", "conditions_note", "labor_count", "material_count", "author_id",
                        "created_at"),
    "diary_labor": ("workspace_id", "project_id", "diary_date", "revision", "position", "labor_count",
                    "trade", "workers", "hours"),
    "diary_materials": ("workspace_id", "project_id", "diary_date", "revision", "position", "material_count",
                        "name", "unit", "quantity"),
    "diary_events": ("workspace_id", "project_id", "diary_date", "version", "revision", "action",
                     "previous_state", "state", "actor_id", "policy_version", "reason", "command_key",
                     "fingerprint", "occurred_at"),
    "quantity_measurements": ("workspace_id", "project_id", "id", "version", "diary_date",
                              "diary_revision", "boq_version", "boq_item_id", "unit", "quantity",
                              "direction", "crew", "location", "evidence", "state", "uom_matches",
                              "author_id", "recorded_by", "created_at", "reason", "supersedes_version",
                              "released_by", "released_at", "diary_entry_id",
                              "diary_approval_version"),
    "quantity_events": ("workspace_id", "project_id", "measurement_id", "event_version",
                        "measurement_version", "action", "previous_state", "state", "actor_id",
                        "reason", "command_key", "fingerprint", "occurred_at"),
    "counterparty_organizations": ("workspace_id", "id", "name", "tax_code", "created_by",
                                   "created_at"),
    "project_counterparties": ("workspace_id", "project_id", "id", "organization_id", "role",
                               "created_by", "created_at"),
    "counterparty_contacts": ("workspace_id", "project_id", "counterparty_id", "id", "name",
                              "position", "phone", "email", "created_by", "created_at"),
    "agreements": ("workspace_id", "project_id", "id", "counterparty_id", "kind", "code",
                   "title", "created_by", "created_at"),
    "agreement_lines": ("workspace_id", "project_id", "agreement_id", "id", "created_by",
                        "created_at"),
    "agreement_line_versions": ("workspace_id", "project_id", "agreement_id", "line_id",
                                "version", "supersedes_version", "boq_version", "boq_item_id",
                                "unit", "quantity", "rate_vnd", "amount_vnd", "reason",
                                "actor_id", "created_at"),
    "counterparty_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                              "fingerprint", "result", "created_at"),
    "supply_allowances": ("workspace_id", "project_id", "id", "created_by", "created_at"),
    "supply_allowance_versions": ("workspace_id", "project_id", "allowance_id", "version",
                                  "supersedes_version", "boq_version", "boq_item_id", "unit",
                                  "limit_quantity", "reason", "actor_id", "created_at",
                                  "status", "proposed_by", "approved_by", "approved_at"),
    "purchase_orders": ("workspace_id", "project_id", "id", "supplier_id", "code", "state",
                        "version", "created_by", "created_at", "issued_by", "issued_at",
                        "cancelled_by", "cancelled_at", "cancel_reason"),
    "purchase_order_lines": ("workspace_id", "project_id", "order_id", "id", "position",
                             "boq_version", "boq_item_id", "unit", "ordered_quantity",
                             "unit_price_vnd", "amount_vnd", "received_quantity", "created_by",
                             "created_at"),
    "supply_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                        "fingerprint", "result", "created_at"),
    "stock_sites": ("workspace_id", "project_id", "id", "code", "name", "created_by",
                    "created_at"),
    "delivery_receipts": ("workspace_id", "project_id", "id", "purchase_order_id", "site_id",
                          "code", "received_on", "created_by", "created_at"),
    "delivery_receipt_lines": ("workspace_id", "project_id", "receipt_id", "id", "position",
                               "order_id", "order_line_id", "boq_version", "boq_item_id",
                               "unit", "quantity", "created_by", "created_at"),
    "stock_movements": ("workspace_id", "project_id", "id", "kind", "direction", "quantity",
                        "site_id", "boq_version", "boq_item_id", "unit", "receipt_line_id",
                        "transfer_id", "reverses_movement_id", "reason", "occurred_on",
                        "actor_id", "created_at"),
    "stock_balances": ("workspace_id", "project_id", "site_id", "boq_version", "boq_item_id",
                       "unit", "opening_quantity", "movement_quantity", "closing_quantity"),
    "stock_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                       "fingerprint", "result", "created_at"),
    "site_attendance": ("workspace_id", "project_id", "id", "business_date", "crew", "member",
                        "role", "hours", "version", "state", "supersedes_id", "reason",
                        "actor_id", "created_at"),
    "attendance_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                            "fingerprint", "result", "created_at"),
    "certification_bases": ("workspace_id", "project_id", "measurement_id", "party_type",
                             "party_id", "direction", "uom", "held", "hold_reason",
                             "held_source_version", "held_at", "created_by", "created_at"),
    "certification_allocations": ("workspace_id", "project_id", "id", "version",
                                   "measurement_id", "measurement_version", "party_type",
                                   "party_id", "direction", "uom", "agreement_id", "line_id",
                                   "contract_version", "quantity", "state",
                                   "supersedes_version", "reason", "actor_id", "created_at",
                                   "retired_at"),
    "certification_certificates": ("workspace_id", "project_id", "id", "allocation_id",
                                    "allocation_version", "measurement_id", "measurement_version",
                                    "agreement_id", "line_id", "contract_version", "party_type",
                                    "party_id", "direction", "uom", "quantity", "decision",
                                    "actor_id", "decided_at", "evidence", "note", "command_key",
                                    "fingerprint"),
    "certification_exceptions": ("workspace_id", "project_id", "id", "measurement_id",
                                  "party_type", "party_id", "direction", "uom", "allocation_id",
                                  "accepted_quantity", "eligible_quantity", "excess", "state",
                                  "reason", "actor_id", "created_at", "resolved_at"),
    "certification_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                                "fingerprint", "result", "created_at"),
    "payment_claims": ("workspace_id", "project_id", "id", "party_type", "party_id", "created_by",
                       "created_at"),
    "claim_revisions": ("workspace_id", "project_id", "claim_id", "revision",
                        "supersedes_revision", "amount_vnd", "note", "reason", "actor_id",
                        "created_at"),
    "claim_certificate_links": ("workspace_id", "project_id", "claim_id", "revision",
                                "certificate_id", "amount_vnd"),
    "claim_decisions": ("workspace_id", "project_id", "claim_id", "revision", "seq", "action",
                        "actor_id", "decided_at", "reason", "command_key", "fingerprint"),
    "advances": ("workspace_id", "project_id", "id", "counterparty_id", "agreement_id",
                 "amount_vnd", "received_on", "note", "created_by", "created_at"),
    "settlements": ("workspace_id", "project_id", "id", "counterparty_id", "agreement_id",
                    "amount_vnd", "settled_on", "note", "created_by", "created_at"),
    "settlement_advance_applications": ("workspace_id", "project_id", "settlement_id",
                                        "advance_id", "amount_vnd", "actor_id", "applied_at"),
    "commercial_commands": ("workspace_id", "project_id", "actor_id", "command_key", "action",
                            "fingerprint", "result", "created_at"),
    "payables": ("workspace_id", "project_id", "id", "claim_id", "claim_revision", "party_type",
                 "party_id", "amount_vnd", "recognized_by", "recognized_at"),
    "payment_evidence": ("workspace_id", "project_id", "id", "counterparty_id", "amount_vnd",
                         "paid_on", "reference", "note", "verified_by", "verified_at"),
    "payable_allocations": ("workspace_id", "project_id", "id", "evidence_id", "payable_id",
                            "amount_vnd", "actor_id", "allocated_at"),
    "payable_adjustments": ("workspace_id", "project_id", "id", "payable_id", "delta_vnd",
                            "reason", "actor_id", "adjusted_at", "status", "proposed_by",
                            "approved_by", "approved_at"),
    "budget_lines": ("workspace_id", "project_id", "id", "work_item_id", "boq_version",
                     "created_by", "created_at"),
    "budget_line_versions": ("workspace_id", "project_id", "budget_line_id", "version",
                             "supersedes_version", "amount_vnd", "reason", "approved_by",
                             "approved_at"),
    "schema_migrations": ("name", "sha256", "applied_at"),
}
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "MAINTAIN")
COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")


def _schema(schema):
    if not isinstance(schema, str) or not re.fullmatch(r"crm_(?:sandbox|test)_[a-z0-9_]{1,40}", schema):
        raise ValueError("Use a dedicated synthetic schema")
    return schema


def configure_schema(db, schema):
    db.execute(sql.SQL("SET search_path TO {},pg_catalog,pg_temp").format(sql.Identifier(_schema(schema))))


def _connect(dsn, schema):
    _schema(schema)
    db = psycopg.connect(dsn, autocommit=True, connect_timeout=3, row_factory=dict_row,
                         options="-c statement_timeout=5000 -c lock_timeout=2000")
    try:
        # Keep the target current for migrations, and explicitly put temporary objects last.
        configure_schema(db, schema)
    except Exception:
        db.close()
        raise
    return db


def connect_migration(dsn, schema):
    """An explicit non-superuser owner connection; schema may not exist until seed()."""
    db = _connect(dsn, schema)
    try:
        row = db.execute("""SELECT current_user AS current_name, session_user AS session_name,
            rolsuper, rolbypassrls FROM pg_catalog.pg_roles WHERE rolname=current_user""").fetchone()
        if (row["current_name"] != row["session_name"] or row["session_name"] != db.info.user
                or row["rolsuper"] or row["rolbypassrls"]):
            raise RuntimeRoleError("Connect directly as the non-superuser migration owner")
    except Exception:
        db.close()
        raise
    return db


def _runtime_identity(cur, name):
    row = cur.execute("""SELECT r.oid,r.rolname,r.rolcanlogin,r.rolsuper,r.rolcreatedb,r.rolcreaterole,
        r.rolreplication,r.rolbypassrls,
        EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid) AS member,
        EXISTS (SELECT 1 FROM pg_catalog.pg_database d WHERE d.datdba=r.oid) AS database_owner,
        pg_catalog.has_database_privilege(r.oid,current_database(),'CREATE') AS database_create,
        (pg_catalog.has_database_privilege(r.oid,current_database(),'CONNECT WITH GRANT OPTION')
         OR pg_catalog.has_database_privilege(r.oid,current_database(),'TEMPORARY WITH GRANT OPTION')) AS database_grantable,
        (pg_catalog.has_parameter_privilege(r.oid,'session_replication_role','SET')
         OR EXISTS (SELECT 1 FROM pg_catalog.pg_parameter_acl p
                    WHERE pg_catalog.has_parameter_privilege(r.oid,p.parname,'ALTER SYSTEM'))
         OR EXISTS (SELECT 1 FROM pg_catalog.pg_settings s
                    WHERE s.context IN ('superuser','superuser-backend')
                      AND pg_catalog.has_parameter_privilege(r.oid,s.name,'SET'))) AS unsafe_parameters,
        EXISTS (SELECT 1 FROM pg_catalog.pg_namespace n WHERE n.nspowner=r.oid
                AND n.nspname !~ '^pg_(toast_)?temp_') AS schema_owner,
        EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                WHERE c.relowner=r.oid AND n.nspname !~ '^pg_(toast_)?temp_') AS object_owner,
        EXISTS (SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
                WHERE p.proowner=r.oid AND n.nspname !~ '^pg_(toast_)?temp_') AS function_owner,
        EXISTS (SELECT 1 FROM pg_catalog.pg_type t JOIN pg_catalog.pg_namespace n ON n.oid=t.typnamespace
                WHERE t.typowner=r.oid AND n.nspname !~ '^pg_(toast_)?temp_') AS type_owner
        FROM pg_catalog.pg_roles r WHERE r.rolname=%s""", (name,)).fetchone()
    if row is None or not row["rolcanlogin"] or any(row[key] for key in (
            "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls", "member",
            "database_owner", "database_create", "database_grantable", "unsafe_parameters", "schema_owner",
            "object_owner", "function_owner", "type_owner")):
        raise RuntimeRoleError("Use a standalone, non-owner runtime login without elevated privileges")
    return row


def _boundary(cur, schema, role):
    oid = role["oid"]
    info = cur.execute("""SELECT n.oid,n.nspowner,r.rolsuper,r.rolbypassrls
        FROM pg_catalog.pg_namespace n JOIN pg_catalog.pg_roles r ON r.oid=n.nspowner
        WHERE n.nspname=%s""", (schema,)).fetchone()
    if info is None or info["rolsuper"] or info["rolbypassrls"]:
        raise RuntimeRoleError("Use an existing schema owned by a non-superuser migration role")
    if not cur.execute("SELECT pg_catalog.has_schema_privilege(%s,%s,'USAGE') AS allowed",
                       (oid, info["oid"])).fetchone()["allowed"]:
        raise RuntimeRoleError("Runtime schema grants are missing")
    if cur.execute("SELECT pg_catalog.has_schema_privilege(%s,%s,'USAGE WITH GRANT OPTION') AS allowed",
                   (oid, info["oid"])).fetchone()["allowed"]:
        raise RuntimeRoleError("Runtime cannot delegate schema access")
    if cur.execute("""SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace
            WHERE nspname !~ '^pg_(toast_)?temp_'
              AND pg_catalog.has_schema_privilege(%s,oid,'CREATE')) AS allowed""", (oid,)).fetchone()["allowed"]:
        raise RuntimeRoleError("Runtime may not create objects in permanent schemas")

    table_rows = cur.execute("""SELECT c.oid,c.relname,c.relowner,c.relkind,
        ARRAY(SELECT pg_catalog.has_table_privilege(%s,c.oid,p) FROM unnest(%s::text[]) AS p) AS allowed,
        ARRAY(SELECT pg_catalog.has_table_privilege(%s,c.oid,p || ' WITH GRANT OPTION')
              FROM unnest(%s::text[]) AS p) AS grantable
        FROM pg_catalog.pg_class c WHERE c.relnamespace=%s AND c.relkind IN ('r','p','v','m','f')""",
                             (oid,list(TABLE_PRIVILEGES),oid,list(TABLE_PRIVILEGES),info["oid"])).fetchall()
    if {row["relname"] for row in table_rows} != TABLES:
        raise RuntimeRoleError("Runtime schema does not match the supported migration contract")
    for row in table_rows:
        expected = [row["relname"] in READ_TABLES, False, False, row["relname"] == "sandbox_sessions",
                    False, False, False, False]
        if row["relowner"] != info["nspowner"] or row["relkind"] != "r" or row["allowed"] != expected or any(row["grantable"]):
            raise RuntimeRoleError("Unexpected runtime table privileges")
    columns = cur.execute("""SELECT c.relname,a.attname,
        ARRAY(SELECT pg_catalog.has_column_privilege(%s,c.oid,a.attnum,p) FROM unnest(%s::text[]) AS p) AS allowed,
        ARRAY(SELECT pg_catalog.has_column_privilege(%s,c.oid,a.attnum,p || ' WITH GRANT OPTION')
              FROM unnest(%s::text[]) AS p) AS grantable
        FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        WHERE c.relnamespace=%s AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped""",
                          (oid,list(COLUMN_PRIVILEGES),oid,list(COLUMN_PRIVILEGES),info["oid"])).fetchall()
    actual = {}
    for row in columns:
        actual.setdefault(row["relname"], set()).add(row["attname"])
    for table, expected_columns in EXPECTED_COLUMNS.items():
        if actual.get(table, set()) != set(expected_columns):
            raise RuntimeRoleError("Runtime schema does not match the supported migration contract")
    for row in columns:
        name, column = row["relname"], row["attname"]
        expected = [name in READ_TABLES, column in INSERT_COLUMNS.get(name,()),
                    column in UPDATE_COLUMNS.get(name,()), False]
        if row["allowed"] != expected or any(row["grantable"]):
            raise RuntimeRoleError("Unexpected runtime column privileges")

    functions = cur.execute("""SELECT p.proname,p.proowner,p.prosecdef,p.provolatile,p.proconfig,
        (p.pronargs=3 AND p.proargtypes[0]='pg_catalog.uuid'::pg_catalog.regtype
         AND p.proargtypes[1]='pg_catalog.uuid'::pg_catalog.regtype
         AND p.proargtypes[2]='pg_catalog.uuid'::pg_catalog.regtype
         AND p.prorettype='pg_catalog.text'::pg_catalog.regtype) AS signature,
        pg_catalog.has_function_privilege(%s,p.oid,'EXECUTE') AS allowed,
        pg_catalog.has_function_privilege(%s,p.oid,'EXECUTE WITH GRANT OPTION') AS grantable,
        EXISTS (SELECT 1 FROM pg_catalog.aclexplode(COALESCE(p.proacl,pg_catalog.acldefault('f',p.proowner))) a
                WHERE a.grantee=0 AND a.privilege_type='EXECUTE') AS public_execute
        FROM pg_catalog.pg_proc p WHERE p.pronamespace=%s""", (oid,oid,info["oid"])).fetchall()
    helpers = 0
    for row in functions:
        helper = row["proname"] == "material_lock_membership" and row["signature"]
        helpers += helper
        if row["proowner"] != info["nspowner"] or row["allowed"] != helper or row["grantable"] or row["public_execute"]:
            raise RuntimeRoleError("Unexpected runtime function privileges")
        if helper and (not row["prosecdef"] or row["provolatile"] != "v"
                       or row["proconfig"] != ["search_path=pg_catalog, pg_temp"]):
            raise RuntimeRoleError("Membership helper must retain its protected execution context")
    if helpers != 1:
        raise RuntimeRoleError("Apply the restricted membership-lock migration first")
    if cur.execute("""SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
            WHERE p.prosecdef AND n.oid<>%s AND n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
              AND n.nspname !~ '^pg_(toast_)?temp_'
              AND pg_catalog.has_schema_privilege(%s,n.oid,'USAGE')
              AND pg_catalog.has_function_privilege(%s,p.oid,'EXECUTE')) AS allowed""",
                   (info["oid"],oid,oid)).fetchone()["allowed"]:
        raise RuntimeRoleError("Runtime can execute an unexpected privileged routine outside its schema")


def validate_runtime(connection, schema, runtime_role=None):
    """Fail closed for owner credentials, role disguises and effective privilege drift."""
    _schema(schema)
    with connection.cursor(row_factory=dict_row) as cur:
        names = cur.execute("SELECT current_user AS current_name,session_user AS session_name").fetchone()
        name = names["current_name"]
        if (name != names["session_name"] or name != connection.info.user
                or (runtime_role is not None and name != runtime_role)):
            raise RuntimeRoleError("Connect directly using the dedicated runtime credentials")
        role = _runtime_identity(cur, name)
        _boundary(cur, schema, role)


def connect_runtime(dsn, schema):
    db = _connect(dsn, schema)
    try:
        validate_runtime(db, schema)
    except Exception:
        db.close()
        raise
    return db


def configure_runtime(connection, schema, runtime_role):
    """Reset and grant one pre-created login in this dedicated schema; no role creation."""
    _schema(schema)
    if not isinstance(runtime_role, str) or not runtime_role:
        raise ValueError("Supply the dedicated runtime role name")
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        owner = cur.execute("""SELECT current_user AS name,session_user AS session_name,r.oid,r.rolsuper,r.rolbypassrls,
            n.nspowner FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_namespace n ON n.nspname=%s
            WHERE r.rolname=current_user""", (schema,)).fetchone()
        if (owner is None or owner["name"] != owner["session_name"] or owner["name"] != connection.info.user
                or owner["rolsuper"] or owner["rolbypassrls"] or owner["nspowner"] != owner["oid"]):
            raise RuntimeRoleError("Configure grants as the directly authenticated, non-superuser schema owner")
        role = _runtime_identity(cur, runtime_role)
        cur.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s,20304))", (schema,))
        shapes = {row["relname"]: set(row["names"]) for row in cur.execute(
            """SELECT c.relname,array_agg(a.attname) AS names
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
            WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f') GROUP BY c.relname""",
            (schema,)).fetchall()}
        for table, expected_columns in EXPECTED_COLUMNS.items():
            if shapes.get(table, set()) != set(expected_columns):
                raise RuntimeRoleError("Runtime schema does not match the supported migration contract")
        target, runtime = sql.Identifier(schema), sql.Identifier(runtime_role)
        cur.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC, {}").format(target,runtime))
        cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM PUBLIC, {}").format(target,runtime))
        cur.execute(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM PUBLIC, {}").format(target,runtime))
        cur.execute(sql.SQL("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM PUBLIC, {}").format(target,runtime))
        # Table REVOKE does not remove pre-existing column grants or their grant options.
        columns = cur.execute("""SELECT c.relname,array_agg(a.attname ORDER BY a.attnum) AS names
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
            WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f') GROUP BY c.relname""", (schema,)).fetchall()
        for row in columns:
            names = sql.SQL(",").join(map(sql.Identifier,row["names"]))
            cur.execute(sql.SQL("REVOKE ALL ({}) ON TABLE {}.{} FROM PUBLIC, {}").format(
                names,target,sql.Identifier(row["relname"]),runtime))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(target,runtime))
        for table in sorted(READ_TABLES):
            cur.execute(sql.SQL("GRANT SELECT ON TABLE {}.{} TO {}").format(target,sql.Identifier(table),runtime))
        for privilege, grants in (("INSERT",INSERT_COLUMNS),("UPDATE",UPDATE_COLUMNS)):
            for table, columns in grants.items():
                cur.execute(sql.SQL("GRANT {} ({}) ON TABLE {}.{} TO {}").format(
                    sql.SQL(privilege),sql.SQL(",").join(map(sql.Identifier,columns)),
                    target,sql.Identifier(table),runtime))
        cur.execute(sql.SQL("GRANT DELETE ON TABLE {}.sandbox_sessions TO {}").format(target,runtime))
        cur.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {}.material_lock_membership(pg_catalog.uuid,pg_catalog.uuid,pg_catalog.uuid) TO {}").format(target,runtime))
        _boundary(cur, schema, role)


def main():
    """Apply forward migrations and scoped grants to an already provisioned synthetic schema."""
    from .migrate import apply
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--schema",required=True)
    opts = parser.parse_args()
    with closing(connect_migration(os.environ["CRM_MIGRATION_DSN"],opts.schema)) as db:
        with db.transaction():
            apply(db)
            configure_runtime(db,opts.schema,os.environ["CRM_RUNTIME_ROLE"])


if __name__ == "__main__":
    main()
