"""Значения по умолчанию: категории ТЗ §21 и матрица документов WORKFLOWS.md §5.2.

Пороги (договор от 10 000 TJS, расписка до 1 000 TJS) — предложение WF-5, директором не утверждены:
это начальные значения, которые CEO меняет в настройках.
"""
from decimal import Decimal

CONTRACT_THRESHOLD = Decimal("10000.00")
ACKNOWLEDGEMENT_LIMIT = Decimal("1000.00")

R, A, C = "REQUIRED", "ALTERNATIVE", "CONDITIONAL"
PAY = [("CASH_RECEIPT", A), ("SALES_RECEIPT", A), ("RECEIPT_SLIP", A)]
PAY_BANK = [*PAY, ("PAYMENT_ORDER", A)]

# code, name, kind, budget_item, is_capital_asset, rules[(doc_type, requirement)]
CATEGORIES = [
    ("EQUIPMENT", "Оборудование", "PROJECT", "EQUIPMENT", False, [("WAYBILL", R), *PAY_BANK, ("CONTRACT", C)]),
    ("MATERIALS", "Материалы", "PROJECT", "MATERIALS", False, [("WAYBILL", R), *PAY_BANK, ("CONTRACT", C)]),
    ("INSTALLATION", "Монтаж", "PROJECT", "INSTALLATION", False,
     [("ACCEPTANCE_ACT", R), ("CONTRACT", R), *PAY_BANK, ("ACKNOWLEDGEMENT", A)]),
    ("SUBCONTRACTORS", "Субподрядчики", "PROJECT", "SUBCONTRACTORS", False,
     [("ACCEPTANCE_ACT", R), ("CONTRACT", R), *PAY_BANK, ("ACKNOWLEDGEMENT", A)]),
    ("PROJECT_TRANSPORT", "Транспорт (проект)", "PROJECT", "TRANSPORT", False, [*PAY, ("ACKNOWLEDGEMENT", A)]),
    ("MEALS", "Питание", "PROJECT", "MEALS", False, [*PAY, ("ACKNOWLEDGEMENT", A)]),
    ("TRAVEL", "Командировки", "PROJECT", "TRAVEL", False, [*PAY, ("ACKNOWLEDGEMENT", A)]),
    ("EQUIPMENT_RENTAL", "Аренда оборудования", "PROJECT", "EQUIPMENT_RENTAL", False, [*PAY_BANK, ("CONTRACT", R)]),
    ("PROJECT_LABOR", "Оплата труда (проект)", "PROJECT", "LABOR", False,
     [("PAYROLL_SHEET", R), ("PAYMENT_ORDER", A), ("ACKNOWLEDGEMENT", A)]),
    ("PROJECT_OTHER", "Прочие расходы проекта", "PROJECT", "OTHER", False, [*PAY_BANK]),
    ("OFFICE_SALARY", "Зарплата офиса", "ADMINISTRATIVE", "", False,
     [("PAYROLL_SHEET", R), ("PAYMENT_ORDER", A), ("ACKNOWLEDGEMENT", A)]),
    ("RENT", "Аренда", "ADMINISTRATIVE", "", False, [*PAY_BANK, ("CONTRACT", R)]),
    ("INTERNET", "Интернет", "ADMINISTRATIVE", "", False, [*PAY_BANK]),
    ("TELECOM", "Связь", "ADMINISTRATIVE", "", False, [*PAY_BANK]),
    ("UTILITIES", "Коммунальные услуги", "ADMINISTRATIVE", "", False, [*PAY_BANK]),
    ("TAXES", "Налоги", "ADMINISTRATIVE", "", False, [("RECEIPT_SLIP", A), ("PAYMENT_ORDER", A)]),
    ("STATIONERY", "Канцелярия", "ADMINISTRATIVE", "", False, [*PAY]),
    ("BANK_FEES", "Банковские комиссии", "ADMINISTRATIVE", "", False, [("RECEIPT_SLIP", A), ("PAYMENT_ORDER", A)]),
    ("TRANSPORT", "Транспорт", "ADMINISTRATIVE", "", False, [*PAY, ("ACKNOWLEDGEMENT", A)]),
    ("SOFTWARE", "Программное обеспечение", "ADMINISTRATIVE", "", False, [*PAY_BANK]),
    ("OFFICE_MAINTENANCE", "Обслуживание офиса", "ADMINISTRATIVE", "", False, [*PAY]),
    ("OTHER", "Прочие расходы", "ADMINISTRATIVE", "", False, [*PAY_BANK]),
    ("CAPITAL_ASSET", "Долгосрочные активы", "CAPITAL_ASSET", "", True, [("WAYBILL", R), *PAY_BANK, ("CONTRACT", C)]),
    ("SUPPLIER_ADVANCE", "Аванс поставщику", "SUPPLIER_ADVANCE", "", False,
     [("CONTRACT", R), ("INVOICE", R), *PAY_BANK]),
]
