# file: lendr_ai_app_any_stock_fixed.py
from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# ----------------------------- Data & Finance -----------------------------

TEXAS_FEES = {
    "TaxRate": 0.0625,
    "DocFee": 150.0,
    "InspectionFee": 7.0,
    "TitleFee": 33.0,
    "Pack": 500.0,
}

MOCK_INVENTORY = {
    # year, make, model, miles, base_price, cost, nada_clean_trade, kbb_lending
    "21-F150": [2021, "Ford", "F-150 XLT", 35000, 48000.0, 44500.0, 43000.0, 45500.0],
    "19-CRV": [2019, "Honda", "CR-V EX", 65000, 24500.0, 21500.0, 20500.0, 22000.0],
    "18-MALIBU": [2018, "Chevy", "Malibu LT", 55000, 18000.0, 15000.0, 14500.0, 16000.0],
}

MOCK_LENDERS = {
    # name: [tier, min_fico, max_fico, max_ltv, max_pti, max_term, base_rate]
    "CU_PRIME": [1, 680, 850, 125.0, 18.0, 84, 0.0599],
    "REG_SUB": [2, 580, 679, 115.0, 15.0, 72, 0.0999],
    "NATL_HP": [3, 500, 579, 100.0, 12.0, 60, 0.1499],
}

PRODUCT_PRICING = {
    "VSC": {"Retail": 3000.0, "Cost": 1200.0},
    "GAP": {"Retail": 900.0, "Cost": 250.0},
}

# ----------------------------- Helpers -----------------------------

def _num(s: Any, default: float = 0.0) -> float:
    try:
        x = str(s).replace(",", "").replace("$", "").strip()
        if x == "":
            return default
        return float(x)
    except Exception:
        return default

def _num_int(s: Any, default: int = 0) -> int:
    try:
        x = str(s).replace(",", "").strip()
        if x == "":
            return default
        return int(float(x))
    except Exception:
        return default

def _normalize(name: str) -> str:
    name = re.sub(r"[\r\n]+", "", name or "")
    name = name.strip().lower()
    name = re.sub(r"[^a-z0-9]+", "", name)
    return name

def _first_present(mapping: Dict[str, Any], *candidates: str) -> Optional[str]:
    for c in candidates:
        if c in mapping:
            return c
    return None

# ----------------------------- CSV loaders -----------------------------

def load_inventory_from_csv(path: str) -> Dict[str, list]:
    """
    Expected messy headers tolerated.
    We interpret:
      - NADA = NADA Clean Trade Value
      - KBB  = KBB Lending Value
    Output per stock:
      [year, make, model, miles, base_price, cost, nada_clean_trade, kbb_lending]
    """
    if not os.path.exists(path):
        return {}
    inv: Dict[str, list] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            nrow = {_normalize(k): v for k, v in row.items()}
            k_stock = _first_present(nrow, "stocknumber", "stock", "stk", "stockno")
            k_year  = _first_present(nrow, "year", "yr")
            k_make  = _first_present(nrow, "make")
            k_model = _first_present(nrow, "model", "series", "trim")
            k_miles = _first_present(nrow, "mileage", "miles", "odometer")
            k_cost  = _first_present(nrow, "totalcost", "totcost", "cost", "dealercost")
            k_nada  = _first_present(nrow, "nadatsiminv", "nadasiminv", "nadacleantrade", "nadact", "nada")
            k_kbb   = _first_present(nrow, "kbblsiminv", "kbbksiminv", "kbblending", "kbbl", "kbb")
            k_sell  = _first_present(nrow, "sellingprice", "sellprice", "ask", "price")

            if not all([k_stock, k_year, k_make, k_model, k_miles]):
                continue

            stock = str(nrow.get(k_stock, "")).strip()
            if not stock:
                continue

            year   = _num_int(nrow.get(k_year), 0)
            make   = str(nrow.get(k_make, "")).strip()
            model  = str(nrow.get(k_model, "")).strip()
            miles  = _num_int(nrow.get(k_miles), 0)
            cost   = _num(nrow.get(k_cost), 0.0) if k_cost else 0.0
            nada   = _num(nrow.get(k_nada), 0.0) if k_nada else 0.0
            kbb    = _num(nrow.get(k_kbb), 0.0) if k_kbb else 0.0
            sell   = _num(nrow.get(k_sell), 0.0) if k_sell else 0.0

            base_price = sell or kbb or nada or (cost * 1.10 if cost > 0 else 0.0)
            inv[stock] = [year, make, model, miles, base_price, cost, nada, kbb]
    return inv

def load_lenders_from_csv(path: str) -> Dict[str, list]:
    """
    Expected (normalized) headers: lendername, tier, minfico, maxfico, maxltv, maxpti, maxterm, baserate
    """
    if not os.path.exists(path):
        return {}
    lenders: Dict[str, list] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            n = {_normalize(k): v for k, v in row.items()}
            name = str(n.get("lendername", "") or n.get("name", "")).strip()
            if not name:
                continue
            try:
                lenders[name] = [
                    _num_int(n.get("tier", 0)),
                    _num_int(n.get("minfico", 0)),
                    _num_int(n.get("maxfico", 850)),
                    float(n.get("maxltv", 125.0)),
                    float(n.get("maxpti", 18.0)),
                    _num_int(n.get("maxterm", 84)),
                    float(n.get("baserate", 0.0599)),
                ]
            except Exception:
                continue
    return lenders

# ----------------------------- Deal math -----------------------------

def calculate_payment(principal: float, annual_rate: float, term_months: int) -> float:
    if term_months <= 0:
        return 0.0
    if annual_rate <= 0:
        return principal / term_months
    r = annual_rate / 12.0
    n = term_months
    factor = (1 + r) ** n
    return principal * (r * factor) / (factor - 1)

def middle_of_three(a: int, b: int, c: int) -> int:
    return sorted([a, b, c])[1]

def _collateral_value(nada_clean_trade: float, kbb_lending: float, mode: str) -> float:
    mode = mode.lower()
    if mode.startswith("nada"):
        return nada_clean_trade
    if mode.startswith("kbb"):
        return kbb_lending
    if mode.startswith("avg"):
        vals = [v for v in (nada_clean_trade, kbb_lending) if v > 0]
        return sum(vals) / len(vals) if vals else 0.0
    return max(nada_clean_trade, kbb_lending)

def _deal_components(price: float, cost: float, add_vsc: bool, add_gap: bool) -> Tuple[float, float, float, float]:
    vsc_r = PRODUCT_PRICING["VSC"]["Retail"] if add_vsc else 0.0
    gap_r = PRODUCT_PRICING["GAP"]["Retail"] if add_gap else 0.0
    vsc_c = PRODUCT_PRICING["VSC"]["Cost"] if add_vsc else 0.0
    gap_c = PRODUCT_PRICING["GAP"]["Cost"] if add_gap else 0.0
    front_gross = price - cost - TEXAS_FEES["Pack"]
    product_gross = (vsc_r - vsc_c) + (gap_r - gap_c)
    return vsc_r, gap_r, front_gross, product_gross

def structure_deal_for_price(
    price: float,
    vehicle: List[Any],
    lenders: Dict[str, list],
    fico: int,
    income: float,
    down_cash: float,
    trade_payoff: float,
    trade_acv: float,
    term_months: int,
    apr_markup: float,
    add_vsc: bool,
    add_gap: bool,
    collateral_mode: str,
) -> List[Dict[str, Any]]:
    year, make, model, mileage, _base_price, cost, nada_ct, kbb_lv = vehicle
    cv = _collateral_value(nada_ct, kbb_lv, collateral_mode)

    sales_tax = price * TEXAS_FEES["TaxRate"]
    fees = TEXAS_FEES["DocFee"] + TEXAS_FEES["InspectionFee"] + TEXAS_FEES["TitleFee"]

    net_trade_equity = trade_acv - trade_payoff
    positive_equity = max(0.0, net_trade_equity)
    negative_equity = max(0.0, -net_trade_equity)

    vsc_r, gap_r, front_gross, product_gross = _deal_components(price, cost, add_vsc, add_gap)
    principal = (price + sales_tax + fees + vsc_r + gap_r + negative_equity) - (down_cash + positive_equity)

    deals: List[Dict[str, Any]] = []
    for lender, (tier, min_fico, max_fico, max_ltv, max_pti, max_term, base_rate) in lenders.items():
        reasons = []
        if not (min_fico <= fico <= max_fico):
            continue
        if term_months > max_term:
            continue

        contract_apr = min(base_rate + apr_markup, 0.2999)
        payment = calculate_payment(principal, contract_apr, term_months)

        ltv = (principal / max(cv, 1e-6)) * 100.0 if cv > 0 else 999.0
        pti = (payment / max(income, 1e-6)) * 100.0 if income > 0 else 999.0

        if ltv > max_ltv:
            reasons.append(f"LTV {ltv:.1f}% > {max_ltv:.1f}%")
        if pti > max_pti:
            reasons.append(f"PTI {pti:.1f}% > {max_pti:.1f}%")

        if reasons:
            continue

        reserve_gross = max(0.0, principal * apr_markup * term_months / 12.0)
        total_gross = front_gross + reserve_gross + product_gross

        deals.append(
            {
                "Lender": lender,
                "Tier": tier,
                "APR": contract_apr,
                "Term": term_months,
                "Payment": payment,
                "AmountFinanced": principal,
                "LTV": ltv,
                "PTI": pti,
                "FrontGross": front_gross,
                "ReserveGross": reserve_gross,
                "ProductGross": product_gross,
                "TotalGross": total_gross,
                "Vehicle": f"{year} {make} {model}",
                "SellingPrice": price,
                "CollateralValue": cv,
            }
        )
    return deals

def optimize_recommendation(deals: List[Dict[str, Any]], objective: str) -> List[Dict[str, Any]]:
    if not deals:
        return []
    key_map = {
        "Lowest Payment": lambda d: (d["Payment"], -d["TotalGross"]),
        "Lowest APR": lambda d: (d["APR"], d["Payment"]),
        "Max Dealership Profit": lambda d: (-d["TotalGross"], d["Payment"]),
        "Easiest Approval": lambda d: (d["LTV"], d["PTI"]),
    }
    deals.sort(key=key_map.get(objective, key_map["Max Dealership Profit"]))
    return deals[:2]

def find_highest_profitable_price(
    vehicle: List[Any],
    lenders: Dict[str, list],
    fico: int,
    income: float,
    down_cash: float,
    trade_payoff: float,
    trade_acv: float,
    term_months: int,
    apr_markup: float,
    add_vsc: bool,
    add_gap: bool,
    collateral_mode: str,
) -> Tuple[Optional[float], List[Dict[str, Any]], str]:
    _y, _mk, _md, _mi, base_price, cost, nada, kbb = vehicle
    lo = max(base_price, cost + TEXAS_FEES["Pack"])
    hi = max(base_price * 1.6, max(nada, kbb) * 1.25, lo)

    if lo <= 0 or hi <= 0:
        return None, [], "Missing baseline pricing/values."

    if not structure_deal_for_price(lo, vehicle, lenders, fico, income, down_cash, trade_payoff, trade_acv,
                                    term_months, apr_markup, add_vsc, add_gap, collateral_mode):
        return None, [], "No approval at baseline price (check income/FICO/collateral)."

    best_price = lo
    while hi - lo > 50:
        mid = (lo + hi) / 2.0
        deals_mid = structure_deal_for_price(mid, vehicle, lenders, fico, income, down_cash, trade_payoff, trade_acv,
                                             term_months, apr_markup, add_vsc, add_gap, collateral_mode)
        if deals_mid:
            best_price = mid
            lo = mid
        else:
            hi = mid

    deals_best = structure_deal_for_price(best_price, vehicle, lenders, fico, income, down_cash, trade_payoff, trade_acv,
                                          term_months, apr_markup, add_vsc, add_gap, collateral_mode)
    deals_best.sort(key=lambda d: (-d["TotalGross"], d["Payment"]))

    probe = best_price + 100
    fail_reason = "Near limit."
    if probe > best_price:
        limiting = []
        _y, _mk, _md, _mi, _bp, _cost, nada_ct, kbb_lv = vehicle
        cv = _collateral_value(nada_ct, kbb_lv, collateral_mode)
        sales_tax = probe * TEXAS_FEES["TaxRate"]
        fees = TEXAS_FEES["DocFee"] + TEXAS_FEES["InspectionFee"] + TEXAS_FEES["TitleFee"]
        vsc_r, gap_r, front_gross, product_gross = _deal_components(probe, _cost, add_vsc, add_gap)
        net_trade_equity = trade_acv - trade_payoff
        principal = (probe + sales_tax + fees + vsc_r + gap_r + max(0, -net_trade_equity)) - (down_cash + max(0, net_trade_equity))
        for name, (tier, min_fico, max_fico, max_ltv, max_pti, max_term, base_rate) in lenders.items():
            if not (min_fico <= fico <= max_fico):
                continue
            if term_months > max_term:
                limiting.append("Term limit")
                continue
            apr = min(base_rate + apr_markup, 0.2999)
            pay = calculate_payment(principal, apr, term_months)
            ltv = (principal / max(cv, 1e-6)) * 100.0 if cv > 0 else 999.0
            pti = (pay / max(income, 1e-6)) * 100.0 if income > 0 else 999.0
            if ltv > max_ltv:
                limiting.append("LTV")
            if pti > max_pti:
                limiting.append("PTI")
        if limiting:
            from collections import Counter
            c = Counter(limiting).most_common()
            fail_reason = "Limiters: " + ", ".join([f"{k}×{v}" for k, v in c])
    return best_price, deals_best, fail_reason

def scan_price_curve(
    vehicle: List[Any],
    lenders: Dict[str, list],
    fico: int,
    income: float,
    down_cash: float,
    trade_payoff: float,
    trade_acv: float,
    term_months: int,
    apr_markup: float,
    add_vsc: bool,
    add_gap: bool,
    collateral_mode: str,
    points: int = 25,
) -> Tuple[List[float], List[float], List[bool]]:
    _y, _mk, _md, _mi, base_price, cost, nada, kbb = vehicle
    lo = max(base_price, cost + TEXAS_FEES["Pack"])
    hi = max(base_price * 1.6, max(nada, kbb) * 1.25, lo)
    xs: List[float] = []
    ys: List[float] = []
    ok: List[bool] = []
    if lo <= 0 or hi <= 0:
        return xs, ys, ok
    for i in range(points):
        p = lo + (hi - lo) * i / (points - 1)
        deals = structure_deal_for_price(p, vehicle, lenders, fico, income, down_cash, trade_payoff, trade_acv,
                                         term_months, apr_markup, add_vsc, add_gap, collateral_mode)
        xs.append(p)
        if deals:
            best = max(deals, key=lambda d: d["TotalGross"])
            ys.append(best["TotalGross"])
            ok.append(True)
        else:
            ys.append(0.0)
            ok.append(False)
    return xs, ys, ok

# ------------------------------- UI (Tkinter) ------------------------------

class LendraApp(ttk.Frame):
    """Two-panel layout + price slider + canvas preview (approval band + gross curve)."""
    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root, padding=10)
        self.root = root
        self.root.title("L.E.N.D.R-AI Deal Optimizer")
        self.pack(fill="both", expand=True)

        default_inv_path = "/mnt/data/inventory.csv"
        self.inventory: Dict[str, list] = (
            load_inventory_from_csv(default_inv_path)
            or load_inventory_from_csv("inventory.csv")
            or MOCK_INVENTORY
        )
        self.lenders: Dict[str, list] = (
            load_lenders_from_csv("lenders.csv")
            or MOCK_LENDERS
        )

        # Form state
        self.entries: Dict[str, ttk.Entry] = {}
        self.combo_vars: Dict[str, tk.StringVar] = {}
        self.combos: Dict[str, ttk.Combobox] = {}  # keep widgets to update options
        self.output_labels: Dict[str, ttk.Label] = {}
        self.vsc_var = tk.BooleanVar(value=True)
        self.gap_var = tk.BooleanVar(value=True)
        self.co_present_var = tk.BooleanVar(value=False)
        self.objective_var = tk.StringVar(value="Max Dealership Profit")
        self.auto_price_var = tk.BooleanVar(value=True)
        self.collateral_mode_var = tk.StringVar(value="Auto (max of NADA/KBB)")

        # Canvas/slider state
        self.canvas: Optional[tk.Canvas] = None
        self.curve_xs: List[float] = []
        self.curve_ys: List[float] = []
        self.curve_ok: List[bool] = []
        self.slider_var = tk.DoubleVar(value=0.0)
        self.slider_min = 0.0
        self.slider_max = 0.0
        self.slider_widget: Optional[ttk.Scale] = None

        # Build UI
        self._build_menu()
        left = ttk.LabelFrame(self, text="Deal Inputs & Customer Data", padding=10)
        right = ttk.LabelFrame(self, text="L.E.N.D.R-AI Recommendation", padding=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right.grid(row=0, column=1, sticky="nsew")

        self._build_inputs(left)
        self._build_outputs(right)
        self._build_footer()

        ttk.Button(self, text="GENERATE / REFRESH", command=self.handle_submit).grid(
            row=1, column=0, columnspan=2, pady=(10, 0)
        )

        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)

        self._status("Ready")
        self._recompute_range_and_curve()

    # ---- Menus / Status ----

    def _build_menu(self) -> None:
        m = tk.Menu(self.root)
        file_m = tk.Menu(m, tearoff=False)
        file_m.add_command(label="Load Inventory CSV…", command=self._load_inventory_csv)
        file_m.add_command(label="Load Lenders CSV…", command=self._load_lenders_csv)
        file_m.add_separator()
        file_m.add_command(label="Save Scenario As…", command=self._save_scenario)
        file_m.add_command(label="Load Scenario…", command=self._load_scenario)
        file_m.add_separator()
        file_m.add_command(label="Exit", command=self.root.destroy)

        act_m = tk.Menu(m, tearoff=False)
        act_m.add_command(label="Auto Highest Profitable", command=self._jump_to_auto_price)
        act_m.add_command(label="Generate", command=self.handle_submit)
        act_m.add_command(label="Copy Results", command=self._copy_results)  # new
        act_m.add_command(label="Clear Form", command=self._clear_form)

        help_m = tk.Menu(m, tearoff=False)
        help_m.add_command(label="About", command=lambda: messagebox.showinfo(
            "About", "L.E.N.D.R-AI Tkinter UI with price slider + approval/gross preview."
        ))

        m.add_cascade(label="File", menu=file_m)
        m.add_cascade(label="Actions", menu=act_m)
        m.add_cascade(label="Help", menu=help_m)
        self.root.config(menu=m)

    def _build_footer(self) -> None:
        bar = ttk.Frame(self, padding=(0, 6, 0, 0))
        bar.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.status_var = tk.StringVar(value="")
        self.stats_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.status_var).pack(side="left")
        ttk.Label(bar, text=" • ").pack(side="left")
        ttk.Label(bar, textvariable=self.stats_var).pack(side="right")
        self._update_stats()

    def _status(self, msg: str) -> None:
        self.status_var.set(msg)

    def _update_stats(self) -> None:
        self.stats_var.set(f"Inventory: {len(self.inventory)} • Lenders: {len(self.lenders)}")

    # ---- Inputs ----

    def _add_entry(self, parent, row: int, label: str, width: int = 18) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 5), pady=2)
        ent = ttk.Entry(parent, width=width)
        ent.grid(row=row, column=1, sticky="we", pady=2)
        self.entries[label] = ent

    def _add_combo(self, parent, row: int, label: str, options: List[str]) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 5), pady=2)
        var = tk.StringVar(parent)
        combo = ttk.Combobox(parent, textvariable=var, values=options, width=16, state="readonly")
        combo.grid(row=row, column=1, sticky="we", pady=2)
        if options:
            var.set(str(options[0]))
        self.combo_vars[label] = var
        self.combos[label] = combo  # keep the widget reference

    def _toggle_cobuyer_fields(self) -> None:
        enabled = self.co_present_var.get()
        for key, widget in self.entries.items():
            if key.startswith("Co "):
                widget.configure(state="normal" if enabled else "disabled")

    def _toggle_price_entry(self) -> None:
        self.entries["Selling Price ($):"].configure(state="disabled" if self.auto_price_var.get() else "normal")

    def _build_inputs(self, parent) -> None:
        buyer = ttk.LabelFrame(parent, text="Buyer Credit & Income", padding=5)
        buyer.grid(row=0, column=0, sticky="nw", padx=5, pady=5)
        self._add_entry(buyer, 0, "Buyer Equifax Score:")
        self._add_entry(buyer, 1, "Buyer Experian Score:")
        self._add_entry(buyer, 2, "Buyer TransUnion Score:")
        self._add_entry(buyer, 3, "Buyer Gross Monthly Income:")
        self._add_entry(buyer, 4, "Buyer Time on Job (Months):")

        cobuyer = ttk.LabelFrame(parent, text="Co-Buyer (Optional)", padding=5)
        cobuyer.grid(row=0, column=1, sticky="nw", padx=5, pady=5)
        ttk.Checkbutton(
            cobuyer, text="Co-Buyer Present?", variable=self.co_present_var, command=self._toggle_cobuyer_fields
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 5))
        self._add_entry(cobuyer, 1, "Co Equifax Score:")
        self._add_entry(cobuyer, 2, "Co Experian Score:")
        self._add_entry(cobuyer, 3, "Co TransUnion Score:")
        self._add_entry(cobuyer, 4, "Co Gross Monthly Income:")
        self._add_entry(cobuyer, 5, "Co Time on Job (Months):")
        self._toggle_cobuyer_fields()

        deal = ttk.LabelFrame(parent, text="Deal & Vehicle", padding=5)
        deal.grid(row=1, column=0, sticky="nw", padx=5, pady=5)

        stock_options = ["ANY"] + list(self.inventory.keys())
        self._add_combo(deal, 0, "Target Stock #:", stock_options)

        self._add_entry(deal, 1, "Cash Down Investment:")
        self._add_entry(deal, 2, "Trade ACV:")
        self._add_entry(deal, 3, "Trade Payoff:")
        self._add_combo(deal, 4, "Desired Term (Months):", ["60", "72", "84"])
        self._add_combo(deal, 5, "Dealer Rate Markup (%):", ["0.01", "0.02", "0.03", "0.04"])
        self._add_entry(deal, 6, "Selling Price ($):")
        ttk.Checkbutton(
            deal, text="Auto (highest profitable)", variable=self.auto_price_var, command=self._toggle_price_entry
        ).grid(row=6, column=2, sticky="w", padx=(8, 0))
        self._toggle_price_entry()

        ttk.Label(deal, text="Collateral for LTV:").grid(row=7, column=0, sticky="w", padx=(0,5))
        ttk.Combobox(
            deal, state="readonly", width=22, textvariable=self.collateral_mode_var,
            values=["Auto (max of NADA/KBB)", "NADA Clean Trade", "KBB Lending", "Average (NADA/KBB)"]
        ).grid(row=7, column=1, sticky="we")

        slider_box = ttk.LabelFrame(parent, text="Price Preview (Approval & Gross)", padding=5)
        slider_box.grid(row=2, column=0, columnspan=2, sticky="ew", padx=5, pady=5)
        self.canvas = tk.Canvas(slider_box, height=180, background="white", highlightthickness=1, highlightbackground="#ccc")
        self.canvas.grid(row=0, column=0, columnspan=3, sticky="ew", padx=4, pady=4)
        self.slider_widget = ttk.Scale(slider_box, from_=0, to=100, orient="horizontal", variable=self.slider_var, command=self._on_slider)
        self.slider_widget.grid(row=1, column=0, sticky="ew", padx=(4,4))
        slider_box.columnconfigure(0, weight=1)
        ttk.Button(slider_box, text="Auto Highest Profitable", command=self._jump_to_auto_price).grid(row=1, column=1, padx=6)
        self.slider_label = ttk.Label(slider_box, text="Price: ---")
        self.slider_label.grid(row=1, column=2, sticky="e")

        fi = ttk.LabelFrame(parent, text="Products & Objective", padding=5)
        fi.grid(row=3, column=0, columnspan=2, sticky="ew", padx=5, pady=5)
        ttk.Checkbutton(fi, text="Include VSC", variable=self.vsc_var).grid(row=0, column=0, sticky="w", padx=5)
        ttk.Checkbutton(fi, text="Include GAP", variable=self.gap_var).grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(fi, text="Optimization Objective:").grid(row=1, column=0, columnspan=2, sticky="w", pady=(5, 0))
        objectives = ["Lowest Payment", "Lowest APR", "Max Dealership Profit", "Easiest Approval"]
        for i, obj in enumerate(objectives):
            ttk.Radiobutton(fi, text=obj, variable=self.objective_var, value=obj).grid(
                row=2 + i // 2, column=i % 2, sticky="w", padx=5
            )

    # ---- Outputs ----

    def _build_outputs(self, parent) -> None:
        ttk.Label(parent, text="BEST RECOMMENDATION", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 5)
        )
        labels = [
            "Vehicle:", "Lender:", "Contract APR:", "Monthly Payment:",
            "Amount Financed:", "LTV (%):", "PTI (%):", "Total Gross ($):", "Resolved Price ($):",
            "Binding Constraints:"
        ]
        for i, text in enumerate(labels, start=1):
            ttk.Label(parent, text=text).grid(row=i, column=0, sticky="w", padx=5, pady=1)
            val = ttk.Label(parent, text="---", foreground="blue", wraplength=380, justify="left")
            val.grid(row=i, column=1, sticky="e", padx=5, pady=1)
            self.output_labels[text] = val

        ttk.Label(parent, text="ALTERNATIVE (Tradeoff)", font=("Segoe UI", 10, "bold")).grid(
            row=len(labels) + 1, column=0, columnspan=2, pady=(10, 0)
        )
        self.alt_label = ttk.Label(parent, text="None", wraplength=380, justify="left")
        self.alt_label.grid(row=len(labels) + 2, column=0, columnspan=2, sticky="w")

    # ---- Actions ----

    def handle_submit(self) -> None:
        try:
            b_eq = _num_int(self.entries["Buyer Equifax Score:"].get())
            b_ex = _num_int(self.entries["Buyer Experian Score:"].get())
            b_tu = _num_int(self.entries["Buyer TransUnion Score:"].get())
            b_mid = middle_of_three(b_eq, b_ex, b_tu)
            b_income = _num(self.entries["Buyer Gross Monthly Income:"].get())

            if self.co_present_var.get():
                c_eq = _num_int(self.entries["Co Equifax Score:"].get())
                c_ex = _num_int(self.entries["Co Experian Score:"].get())
                c_tu = _num_int(self.entries["Co TransUnion Score:"].get())
                c_mid = middle_of_three(c_eq, c_ex, c_tu)
                c_income = _num(self.entries["Co Gross Monthly Income:"].get())
                effective_fico = min(b_mid, c_mid)  # why: conservative lenders use lower mid
                effective_income = b_income + c_income
            else:
                effective_fico = b_mid
                effective_income = b_income

            down = _num(self.entries["Cash Down Investment:"].get())
            trade_acv = _num(self.entries["Trade ACV:"].get())
            trade_payoff = _num(self.entries["Trade Payoff:"].get())

            stock_id = self.combo_vars["Target Stock #:"].get()
            term = _num_int(self.combo_vars["Desired Term (Months):"].get(), 60)
            apr_markup = float(self.combo_vars["Dealer Rate Markup (%):"].get() or 0.02)

            add_vsc = self.vsc_var.get()
            add_gap = self.gap_var.get()
            objective = self.objective_var.get()
            collateral_mode = self.collateral_mode_var.get()

            if effective_income <= 0:
                raise ValueError("Income must be > 0.")
        except Exception as exc:
            messagebox.showerror("Input error", f"Check your inputs. {exc}")
            return

        if stock_id == "ANY":
            candidates_to_check = list(self.inventory.keys())
        else:
            candidates_to_check = [stock_id]

        all_valid_structures: List[Dict[str, Any]] = []

        for candidate_stock in candidates_to_check:
            vehicle = self.inventory.get(candidate_stock)
            if not vehicle:
                continue

            use_auto_price = True if stock_id == "ANY" else self.auto_price_var.get()

            resolved_price: Optional[float] = None
            deals_for_car: List[Dict[str, Any]] = []
            binding = "—"

            if use_auto_price:
                resolved_price, deals_at_best, binding = find_highest_profitable_price(
                    vehicle=vehicle, lenders=self.lenders, fico=effective_fico, income=effective_income,
                    down_cash=down, trade_payoff=trade_payoff, trade_acv=trade_acv, term_months=term,
                    apr_markup=apr_markup, add_vsc=add_vsc, add_gap=add_gap,
                    collateral_mode=collateral_mode,
                )
                if resolved_price is not None:
                    deals_for_car = optimize_recommendation(deals_at_best, objective)
            else:
                resolved_price = max(self.slider_min, min(self.slider_max, float(self.slider_var.get())))
                deals_for_car = structure_deal_for_price(
                    resolved_price, vehicle, self.lenders, effective_fico, effective_income, down, trade_payoff, trade_acv,
                    term, apr_markup, add_vsc, add_gap, collateral_mode
                )
                deals_for_car = optimize_recommendation(deals_for_car, objective)
                _, _, binding = find_highest_profitable_price(
                    vehicle=vehicle, lenders=self.lenders, fico=effective_fico, income=effective_income,
                    down_cash=down, trade_payoff=trade_payoff, trade_acv=trade_acv, term_months=term,
                    apr_markup=apr_markup, add_vsc=add_vsc, add_gap=add_gap, collateral_mode=collateral_mode
                )

            if deals_for_car:
                best_deal = deals_for_car[0]
                best_deal["_StockID"] = candidate_stock
                best_deal["_ResolvedPrice"] = resolved_price
                best_deal["_Binding"] = binding
                best_deal["_IsAuto"] = use_auto_price
                best_deal["_AllDeals"] = deals_for_car
                all_valid_structures.append(best_deal)

        key_map = {
            "Lowest Payment": lambda d: (d["Payment"], -d["TotalGross"]),
            "Lowest APR": lambda d: (d["APR"], d["Payment"]),
            "Max Dealership Profit": lambda d: (-d["TotalGross"], d["Payment"]),
            "Easiest Approval": lambda d: (d["LTV"], d["PTI"]),
        }
        all_valid_structures.sort(key=key_map.get(objective, key_map["Max Dealership Profit"]))

        if not all_valid_structures:
            self._update_output([])
            return

        winner = all_valid_structures[0]

        if stock_id == "ANY":
            self.combo_vars["Target Stock #:"].set(winner["_StockID"])
            self.auto_price_var.set(True)
            self._toggle_price_entry()
            self._status(f"Selected best vehicle: {winner['_StockID']}")

        deals = winner["_AllDeals"]
        resolved_price = winner["_ResolvedPrice"]
        binding = winner["_Binding"]
        is_auto = winner["_IsAuto"]

        self._update_output(deals, resolved_price, is_auto=is_auto, binding=binding)

        # Update curve & slider bounds for the chosen stock
        y, mk, md, mi, base_price, cost, nada, kbb = self.inventory[winner["_StockID"]]
        lo = max(base_price, cost + TEXAS_FEES["Pack"])
        hi = max(base_price * 1.6, max(nada, kbb) * 1.25, lo + 1)
        self.slider_min, self.slider_max = lo, hi
        if self.slider_widget:
            self.slider_widget.config(from_=lo, to=hi)  # why: keep UI range accurate
        if resolved_price is not None:
            self.slider_var.set(resolved_price)

        self._recompute_curve_only(effective_fico, effective_income, down, trade_payoff, trade_acv, term, apr_markup, add_vsc, add_gap, collateral_mode)

    def _update_output(self, best: List[Dict[str, Any]], resolved_price: Optional[float] = None, is_auto: bool = False, binding: str = "—") -> None:
        for lbl in self.output_labels.values():
            lbl.config(text="---")
        self.alt_label.config(text="None")

        if not best:
            self._status("No compliant structure")
            messagebox.showwarning("No approval", "No compliant deal could be structured.")
            return

        p = best[0]
        self.output_labels["Vehicle:"].config(text=p["Vehicle"])
        self.output_labels["Lender:"].config(text=f"{p['Lender']} (Tier {p['Tier']})")
        self.output_labels["Contract APR:"].config(text=f"{p['APR']*100:.2f}%")
        self.output_labels["Monthly Payment:"].config(text=f"${p['Payment']:,.2f}")
        self.output_labels["Amount Financed:"].config(text=f"${p['AmountFinanced']:,.2f}")
        self.output_labels["LTV (%):"].config(text=f"{p['LTV']:.1f}%")
        self.output_labels["PTI (%):"].config(text=f"{p['PTI']:.1f}%")
        self.output_labels["Total Gross ($):"].config(text=f"${p['TotalGross']:,.2f}")
        if resolved_price is None:
            resolved_price = p.get("SellingPrice", None)
        if resolved_price is not None:
            tag = " (auto)" if is_auto else ""
            self.output_labels["Resolved Price ($):"].config(text=f"${resolved_price:,.2f}{tag}")
        self.output_labels["Binding Constraints:"].config(text=binding)

        if len(best) > 1:
            alt = best[1]
            pay_diff = alt["Payment"] - p["Payment"]
            gross_diff = alt["TotalGross"] - p["TotalGross"]
            msg = (
                f"Alt lender: {alt['Lender']} (Tier {alt['Tier']}) | Term {alt['Term']} mo\n"
                f"Payment: ${alt['Payment']:,.2f} ({'+' if pay_diff>0 else ''}{pay_diff:,.2f} vs best)\n"
                f"Total gross: ${alt['TotalGross']:,.2f} ({'+' if gross_diff>0 else ''}{gross_diff:,.2f} vs best)"
            )
            self.alt_label.config(text=msg)

        self._status("Recommendation ready")

    # ---- Slider/Canvas ----

    def _recompute_range_and_curve(self) -> None:
        stock_id = self.combo_vars["Target Stock #:"].get() if "Target Stock #:" in self.combo_vars else None

        if stock_id == "ANY":
            self.slider_min, self.slider_max = 0, 100
            if self.slider_widget:
                self.slider_widget.config(from_=0, to=100)
            self.slider_var.set(0)
            self._draw_canvas([], [], [])
            return

        vehicle = self.inventory.get(stock_id) if stock_id else None
        if not vehicle:
            return
        _y, _mk, _md, _mi, base_price, cost, nada, kbb = vehicle
        lo = max(base_price, cost + TEXAS_FEES["Pack"])
        hi = max(base_price * 1.6, max(nada, kbb) * 1.25, lo + 1)
        self.slider_min, self.slider_max = lo, hi
        if self.slider_widget:
            self.slider_widget.config(from_=lo, to=hi)
        self.slider_var.set(lo)
        self._draw_canvas([], [], [])

    def _recompute_curve_only(self, fico, income, down, payoff, acv, term, markup, add_vsc, add_gap, collateral_mode) -> None:
        stock_id = self.combo_vars["Target Stock #:"].get()
        if stock_id == "ANY":
            return
        vehicle = self.inventory.get(stock_id)
        if not vehicle:
            return
        xs, ys, ok = scan_price_curve(vehicle, self.lenders, fico, income, down, payoff, acv, term, markup, add_vsc, add_gap, collateral_mode)
        self.curve_xs, self.curve_ys, self.curve_ok = xs, ys, ok
        self._draw_canvas(xs, ys, ok)

    def _on_slider(self, _evt=None) -> None:
        price = float(self.slider_var.get())
        self.slider_label.config(text=f"Price: ${price:,.0f}")
        if self.auto_price_var.get():
            return
        try:
            stock_id = self.combo_vars["Target Stock #:"].get()
            if stock_id == "ANY":
                return
            vehicle = self.inventory.get(stock_id)
            if not vehicle:
                return
            b_eq = _num_int(self.entries["Buyer Equifax Score:"].get())
            b_ex = _num_int(self.entries["Buyer Experian Score:"].get())
            b_tu = _num_int(self.entries["Buyer TransUnion Score:"].get())
            fico = middle_of_three(b_eq, b_ex, b_tu)
            income = _num(self.entries["Buyer Gross Monthly Income:"].get())
            if self.co_present_var.get():
                c_eq = _num_int(self.entries["Co Equifax Score:"].get())
                c_ex = _num_int(self.entries["Co Experian Score:"].get())
                c_tu = _num_int(self.entries["Co TransUnion Score:"].get())
                c_mid = middle_of_three(c_eq, c_ex, c_tu)
                fico = min(fico, c_mid)
                income += _num(self.entries["Co Gross Monthly Income:"].get())
            down = _num(self.entries["Cash Down Investment:"].get())
            acv = _num(self.entries["Trade ACV:"].get())
            payoff = _num(self.entries["Trade Payoff:"].get())
            term = _num_int(self.combo_vars["Desired Term (Months):"].get(), 60)
            markup = float(self.combo_vars["Dealer Rate Markup (%):"].get() or 0.02)
            collateral_mode = self.collateral_mode_var.get()

            deals = structure_deal_for_price(price, vehicle, self.lenders, fico, income, down, payoff, acv, term, markup, self.vsc_var.get(), self.gap_var.get(), collateral_mode)
            deals = optimize_recommendation(deals, self.objective_var.get())
            if deals:
                self._update_output(deals, price, is_auto=False, binding="—")
            self._draw_canvas(self.curve_xs, self.curve_ys, self.curve_ok, cursor_price=price)
        except Exception:
            pass

    def _jump_to_auto_price(self) -> None:
        self.auto_price_var.set(True)
        self._toggle_price_entry()
        self.handle_submit()
        txt = self.output_labels["Resolved Price ($):"].cget("text")
        try:
            val = float(txt.replace("$", "").replace(",", "").split()[0])
            self.slider_var.set(val)
            self._draw_canvas(self.curve_xs, self.curve_ys, self.curve_ok, cursor_price=val)
        except Exception:
            pass

    def _draw_canvas(self, xs: List[float], ys: List[float], ok: List[bool], cursor_price: Optional[float] = None) -> None:
        if not self.canvas:
            return
        c = self.canvas
        c.delete("all")
        w = int(c.winfo_width() or c["width"])
        h = int(c.winfo_height() or c["height"])
        pad = 30
        c.create_line(pad, h - pad, w - pad, h - pad)
        c.create_line(pad, pad, pad, h - pad)
        if not xs:
            return
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys) if any(ys) else (0.0, 1.0)
        if abs(max_x - min_x) < 1e-9:
            return
        if max_y - min_y < 1e-6:
            max_y = min_y + 1.0

        def sx(x): return pad + (x - min_x) / (max_x - min_x) * (w - 2 * pad)
        def sy(y): return h - pad - (y - min_y) / (max_y - min_y) * (h - 2 * pad)

        for i in range(1, len(xs)):
            if ok[i-1] or ok[i]:
                x1, x2 = sx(xs[i-1]), sx(xs[i])
                c.create_rectangle(x1, pad, x2, h - pad, fill="#e8f5e9", outline="")

        pts = []
        for x, y in zip(xs, ys):
            pts.extend([sx(x), sy(y)])
        if len(pts) >= 4:
            c.create_line(*pts, width=2)

        if cursor_price is not None and min_x < max_x:
            cx = sx(cursor_price)
            c.create_line(cx, pad, cx, h - pad, dash=(3, 3))
            c.create_text(cx, pad + 10, text=f"${cursor_price:,.0f}", anchor="n")

    # ---- Utilities ----

    def _clear_form(self) -> None:
        for _, e in self.entries.items():
            e.delete(0, tk.END)
        self.auto_price_var.set(True)
        self._toggle_price_entry()
        self.co_present_var.set(False)
        self._toggle_cobuyer_fields()
        self._status("Form cleared")

    def _copy_results(self) -> None:
        lines = []
        for k in [
            "Vehicle:", "Lender:", "Contract APR:", "Monthly Payment:", "Amount Financed:",
            "LTV (%):", "PTI (%):", "Total Gross ($):", "Resolved Price ($):", "Binding Constraints:"
        ]:
            lines.append(f"{k} {self.output_labels[k].cget('text')}")
        alt = self.alt_label.cget("text")
        if alt and alt != "None":
            lines.append("\nAlternative:\n" + alt)
        text = "\n".join(lines)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._status("Results copied to clipboard")

    def _save_scenario(self) -> None:
        data = {k: e.get() for k, e in self.entries.items()}
        data.update({k: v.get() for k, v in self.combo_vars.items()})
        data["co_present"] = self.co_present_var.get()
        data["vsc"] = self.vsc_var.get()
        data["gap"] = self.gap_var.get()
        data["objective"] = self.objective_var.get()
        data["auto_price"] = self.auto_price_var.get()
        data["collateral_mode"] = self.collateral_mode_var.get()

        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        self._status(f"Scenario saved: {Path(path).name}")

    def _load_scenario(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json"), ("All Files", "*.*")])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            messagebox.showerror("Load failed", f"Invalid scenario file.\n{exc}")
            return

        # why: restore state predictably
        for k, e in self.entries.items():
            e.delete(0, tk.END)
            if k in data:
                e.insert(0, str(data[k]))
        for k, v in self.combo_vars.items():
            if k in data:
                v.set(str(data[k]))

        self.co_present_var.set(bool(data.get("co_present", False)))
        self.vsc_var.set(bool(data.get("vsc", True)))
        self.gap_var.set(bool(data.get("gap", True)))
        self.objective_var.set(str(data.get("objective", "Max Dealership Profit")))
        self.auto_price_var.set(bool(data.get("auto_price", True)))
        self.collateral_mode_var.set(str(data.get("collateral_mode", "Auto (max of NADA/KBB)")))
        self._toggle_cobuyer_fields()
        self._toggle_price_entry()
        self._recompute_range_and_curve()
        self._status(f"Loaded: {Path(path).name}")

    def _load_inventory_csv(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("CSV", "*.csv"), ("All Files", "*.*")])
        if not path:
            return
        new_inv = load_inventory_from_csv(path)
        if not new_inv:
            messagebox.showwarning("No data", "No inventory loaded (file empty or invalid).")
            return
        self.inventory = new_inv

        stock_options = ["ANY"] + list(self.inventory.keys())
        # update both var default and combobox items
        self.combos["Target Stock #:"].config(values=stock_options)
        self.combo_vars["Target Stock #:"].set("ANY")

        self._recompute_range_and_curve()
        self._update_stats()
        self._status("Inventory loaded")

    def _load_lenders_csv(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("CSV", "*.csv"), ("All Files", "*.*")])
        if not path:
            return
        new_lend = load_lenders_from_csv(path)
        if not new_lend:
            messagebox.showwarning("No data", "No lenders loaded (file empty or invalid).")
            return
        self.lenders = new_lend
        self._status("Lenders loaded")
        self._update_stats()

def main() -> None:
    root = tk.Tk()
    style = ttk.Style(root)
    for theme in ("clam", "vista", "xpnative", "alt", "default"):
        if theme in style.theme_names():
            try:
                style.theme_use(theme)
                break
            except Exception:
                pass
    style.configure("TButton", padding=(8, 6))
    style.configure("TEntry", padding=(4, 3))

    app = LendraApp(root)
    root.geometry("1100x640")
    root.minsize(980, 560)
    root.mainloop()

if __name__ == "__main__":
    main()
