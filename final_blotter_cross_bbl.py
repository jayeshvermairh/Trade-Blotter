"""
Trade Blotter & PnL Simulator (Dash)
------------------------------------
Features:
- File-backed open/closed trades with robust atomic-ish JSON writes
- Trade blotter: add trades, mark wrong entries, close trades
- PnL simulator: mark/exit/waiting/hypothetical scenarios
- Two-leg spread bid/offer calculator with optional auto-fill

Notes:
- Contract size is fixed at 1,000 (adjust CONTRACT_SIZE if needed)
- Timestamps (CloseDate) are stored in UTC ISO8601
"""

import json
import os
import tempfile
import time
import shutil
import uuid
from datetime import datetime

import pandas as pd
from dash import Dash, html, dcc, dash_table, Input, Output, State, ctx, no_update
import dash_bootstrap_components as dbc

# === File paths ===
TRADE_FILE = "trades.json"
CLOSED_TRADE_FILE = "closed_trades.json"

# === Utils: atomic JSON I/O ===
def _atomic_write(path: str, data: dict | list):
    # Write JSON safely using temp file + os.replace for atomic-ish writes.
    # Retries if locked by OneDrive/antivirus. Falls back to copy if needed.
    dirpath = os.path.dirname(os.path.abspath(path)) or "."
    basename = os.path.basename(path)
    # create a unique temp file in the same directory
    fd, tmp_path = tempfile.mkstemp(prefix=basename + ".", suffix=".tmp", dir=dirpath)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        # retry replace a few times in case another process (e.g., OneDrive) has the file open
        for _ in range(20):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                time.sleep(0.15)
        # final fallback (non-atomic) if still locked
        shutil.copyfile(tmp_path, path)
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def compute_pnl(entry: float, current: float, qty: float, side: str) -> float:

    # PnL formula: (current - entry) * size * 1000
    # Buy → positive when current > entry, Sell → positive when current < entry
    direction = 1 if str(side).strip().lower() == "buy" else -1
    return round((float(current) - float(entry)) * float(qty) * 1000 * direction, 2)


def load_trades() -> list[dict]:
    # Load open trades from JSON, normalise fields, compute PnL
    try:
        with open(TRADE_FILE, "r", encoding="utf-8") as f:
            trades = json.load(f)
    except Exception:
        trades = []

    # normalise / backfill fields
    normalized = []
    for t in trades:
        t.setdefault("TradeId", t.get("trade_id") or str(uuid.uuid4()))
        t.setdefault("Action", "")
        # default current to entry for safety
        t.setdefault("Current", t.get("Entry"))
        # ensure numeric types where possible
        for k in ("Entry", "Current", "Size"):
            try:
                t[k] = float(t[k])
            except Exception:
                pass
        t["PnL"] = compute_pnl(t.get("Entry", 0), t.get("Current", 0), t.get("Size", 0), t.get("Side", "Buy"))
        normalized.append(t)
    return normalized

# Save open trades back to the file
def save_trades(trades: list[dict]):
    _atomic_write(TRADE_FILE, trades)


def load_closed_trades() -> list[dict]:
    # Load closed trades from JSON, and normalise fields
    try:
        with open(CLOSED_TRADE_FILE, "r", encoding="utf-8") as f:
            closed = json.load(f)
    except Exception:
        closed = []
    # normalize
    out = []
    for r in closed:
        r.setdefault("TradeId", r.get("TradeId") or str(uuid.uuid4()))
        r.setdefault("Action", "")
        # Coerce numerics if present
        for k in ("Entry", "Size", "closed", "RealisedPnL"):
            if k in r:
                try:
                    r[k] = float(r[k])
                except Exception:
                    pass
        out.append(r)
    return out

def save_closed_trades(closed: list[dict]):
    # Save closed trades back to file
    _atomic_write(CLOSED_TRADE_FILE, closed)

# === Dash App ===
app = Dash(__name__, suppress_callback_exceptions=True, external_stylesheets=[dbc.themes.LUX])
app.title = "Trade Blotter & PnL Simulator"

# --- Layout: Blotter Tab ---
blotter_layout = html.Div([
    html.H2("📄 Trade Blotter"),

    # Totals (top)
    html.Div(id="book-pnl", style={"fontWeight": "bold", "fontSize": "25px", "marginBottom": "12px"}),
    html.Div(id="live-pnl", style={"fontWeight": "bold", "fontSize": "18px", "marginBottom": "4px"}),

    # Open trades table
    dash_table.DataTable(
        id="blotter-table",
        columns=[
            {"name": "Side",    "id": "Side",    "type": "text",   "editable": False},
            {"name": "Product", "id": "Product", "type": "text",   "editable": False},
            {"name": "Tenor",   "id": "Tenor",   "type": "text",   "editable": False},
            {"name": "Entry",   "id": "Entry",   "type": "numeric","editable": False},
            {"name": "Size",    "id": "Size",    "type": "numeric","editable": False},
            {"name": "Current", "id": "Current", "type": "numeric","editable": True},
            {"name": "PnL",     "id": "PnL",     "type": "numeric","editable": False},
            {"name": "Action",  "id": "Action",  "presentation": "dropdown", "editable": True},
            {"name": "TradeId", "id": "TradeId", "type": "text",   "editable": False},
        ],
        hidden_columns=["TradeId"],
        data=load_trades(),
        editable=False,
        row_deletable=False,
        style_cell={"textAlign": "center"},
        style_header={"backgroundColor": "#333", "color": "white"},
        dropdown_conditional=[
            {
                "if": {"column_id": "Action"},
                "options": [
                    {"label": "Wrong Entry", "value": "wrong"},
                    {"label": "Close Trade (TP/SL)", "value": "close"},
                ],
            }
        ],
        # allow dropsdowns to overflow cleanly
        style_data_conditional=[
            {
                "if": {"column_id": "Action"},
                "minWidth": "150px",
                "width": "150px",
                "maxWidth": "200px",
                "overflow": "visible",
                "textOverflow": "clip",
                "whiteSpace": "normal",
            }
        ],
        style_table={"overflowX": "auto", "overflowY": "visible"},
        css=[
            # Let dropdown menus overflow the table and stack above other elements
            {"selector": ".dash-table-container", "rule": "overflow: visible !important;"},
            {"selector": ".dash-spreadsheet-container .dash-spreadsheet-inner", "rule": "overflow: visible !important;"},
            {"selector": ".dash-spreadsheet .dash-dropdown", "rule": "position: initial !important;"},
            {"selector": ".Select-menu-outer", "rule": "display:block !important; z-index: 4000;"},
            {"selector": ".Select-menu", "rule": "display:block !important; z-index: 4000;"},
        ],
    ),

    # Trade entry controls (side, product, tenor, prices, size)
    html.Div([
        dcc.Dropdown(
            id="input-side",
            options=[{"label": "Buy", "value": "Buy"}, {"label": "Sell", "value": "Sell"}],
            placeholder="Select Side",
            style={"width": "150px"},
        ),
        dcc.Input(id="input-product", type="text", placeholder="Product"),
        dcc.Input(id="input-tenor", type="text", placeholder="Tenor"),
        dcc.Input(id="input-entry", type="number", placeholder="Entry Price"),
        dcc.Input(id="input-size", type="number", placeholder="Size"),
        dcc.Input(id="input-current", type="number", placeholder="Current Price"),
        html.Button("Add Trade", id="add-trade-btn", n_clicks=0),
    ], style={"display": "flex", "gap": "10px", "marginTop": "12px", "marginBottom": "20px"}),

    html.Hr(),
    html.H4("📦 Closed Trades"),
    html.Div(id="realised-pnl", style={"fontWeight": "bold", "fontSize": "18px", "marginBottom": "8px"}),

    # Closed trades table
    dash_table.DataTable(
        id="closed-trades-table",
        columns=[
            {"name": "Side",        "id": "Side",        "type": "text",    "editable": False},
            {"name": "Product",     "id": "Product",     "type": "text",    "editable": False},
            {"name": "Tenor",       "id": "Tenor",       "type": "text",    "editable": False},
            {"name": "Entry",       "id": "Entry",       "type": "numeric", "editable": False},
            {"name": "Size",        "id": "Size",        "type": "numeric", "editable": False},
            {"name": "Closed",      "id": "closed",      "type": "numeric", "editable": False},
            {"name": "RealisedPnL", "id": "RealisedPnL", "type": "numeric", "editable": False},
            {"name": "CloseDate",   "id": "CloseDate",   "type": "text",    "editable": False},
            {"name": "CloseReason", "id": "CloseReason", "presentation": "dropdown", "editable": True},
            {"name": "Action",      "id": "Action",      "presentation": "dropdown", "editable": True},
            {"name": "TradeId",     "id": "TradeId",     "type": "text",    "editable": False},
        ],
        hidden_columns=["TradeId"],
        data=load_closed_trades(),
        editable=False,
        style_cell={"textAlign": "center"},
        style_header={"backgroundColor": "#111", "color": "white"},
        dropdown={  # Dropdowns for reasons and actions
            "CloseReason": {
                "options": [
                    {"label": "Take Profit", "value": "Take Profit"},
                    {"label": "Stop Out", "value": "Stop Out"},
                ]
            },
            "Action": {"options": [{"label": "Wrong Close (remove)", "value": "remove"}]},
        },
        style_data_conditional=[
            {
                "if": {"column_id": "Action"},
                "minWidth": "150px",
                "width": "150px",
                "maxWidth": "200px",
                "overflow": "visible",
                "textOverflow": "clip",
                "whiteSpace": "normal",
            },
            {
                "if": {"column_id": "CloseReason"},
                "minWidth": "150px",
                "width": "150px",
                "maxWidth": "200px",
                "overflow": "visible",
                "textOverflow": "clip",
                "whiteSpace": "normal",
            },
        ],
        style_table={"overflowX": "auto", "overflowY": "visible"},
        css=[
            {"selector": ".dash-table-container", "rule": "overflow: visible !important;"},
            {"selector": ".dash-spreadsheet-container .dash-spreadsheet-inner", "rule": "overflow: visible !important;"},
            {"selector": ".dash-spreadsheet .dash-dropdown", "rule": "position: initial !important;"},
            {"selector": ".Select-menu-outer", "rule": "display:block !important; z-index: 4000;"},
            {"selector": ".Select-menu", "rule": "display:block !important; z-index: 4000;"},
        ],
    ),
])

# --- Layout: PnL Simulator Tab ---
pnl_layout = dbc.Container([
    html.H4("🧮 Spread Bid-Offer Calculator"),
    # Headers row
    dbc.Row([
        dbc.Col(html.Label(""), width=1),
        dbc.Col(html.Label("Bid"), width=2),
        dbc.Col(html.Label("Offer"), width=2),
    ], className="mb-1"),
    # Leg 1 row
    dbc.Row([
        dbc.Col(html.Label("Leg 1"), width=1),
        dbc.Col(dcc.Input(id="leg1-bid", type="number", placeholder="Leg 1 Bid"), width=2),
        dbc.Col(dcc.Input(id="leg1-offer", type="number", placeholder="Leg 1 Offer"), width=2),
    ], className="mb-2"),
    # Leg 2 row + toggle
    dbc.Row([
        dbc.Col(html.Label("Leg 2"), width=1),
        dbc.Col(dcc.Input(id="leg2-bid", type="number", placeholder="Leg 2 Bid"), width=2),
        dbc.Col(dcc.Input(id="leg2-offer", type="number", placeholder="Leg 2 Offer"), width=2),
        dbc.Col(
            dbc.Checklist(
                id="use-spread-toggle",
                options=[{"label": " Use Spread Bid/Offer", "value": "use"}],
                value=[],
                switch=True,
                inline=True,
            ),
            width="auto",
            style={"marginTop": "8px"},
        ),
    ], className="mb-2"),

    html.H2("📈 PnL Simulator", className="my-3"),
    html.Div(id="spread-output", style={"fontWeight": "bold", "marginBottom": "20px"}),
    html.Hr(),

    # Dropdown to select trade we wish to run scenario analysis on
    dcc.Dropdown(id="trade-select", options=[], placeholder="Select a trade", className="mb-3"),

    # Inputs for bid/offer/hypothetical exit
    dbc.Row([
        dbc.Col(dcc.Input(id="input-bid", type="number", placeholder="Bid", debounce=True), width=2),
        dbc.Col(dcc.Input(id="input-offer", type="number", placeholder="Offer", debounce=True), width=2),
        dbc.Col(dcc.Input(id="input-hypo-exit", type="number", placeholder="Hypothetical Exit", debounce=True), width=3),
    ], className="mb-3"),

    html.Div(id="pnl-results", className="mt-3"),
])

# --- Tabs Wrapper ---
app.layout = html.Div([
    dcc.Tabs(id="tabs", value="blotter", children=[
        dcc.Tab(label="📄 Trade Blotter", value="blotter"),
        dcc.Tab(label="📈 PnL Simulator", value="pnl"),
    ]),
    html.Div(id="tab-content"),
])

# Give Dash knowledge of all components used across tabs to avoid nonexistent-ID errors
app.validation_layout = html.Div([app.layout, blotter_layout, pnl_layout])

# === Callbacks ===
@app.callback(Output("tab-content", "children"), Input("tabs", "value"))
def switch_tab(tab):
    # Switch between blotter and pnl layouts
    return blotter_layout if tab == "blotter" else pnl_layout

@app.callback(
    Output("blotter-table", "data"),
    Output("book-pnl", "children"),
    Output("live-pnl", "children"),
    Output("closed-trades-table", "data"),
    Output("realised-pnl", "children"),
    Input("add-trade-btn", "n_clicks"),
    Input("blotter-table", "data_timestamp"),
    Input("closed-trades-table", "data_timestamp"),
    State("blotter-table", "data"),
    State("closed-trades-table", "data"),
    State("input-side", "value"),
    State("input-product", "value"),
    State("input-tenor", "value"),
    State("input-entry", "value"),
    State("input-size", "value"),
    State("input-current", "value"),
)
def update_table(n_clicks, blotter_ts, closed_ts,
                 open_trades, closed_trades_state,
                 side, product, tenor, entry, size, current):
    # Main State handler
    # - Add new trades 
    # - Update open trades (wrong/close)
    # - Update Closed trades (remove)
    triggered = ctx.triggered_id
    trades = load_trades()

    # 1) Add new trade
    if triggered == "add-trade-btn":
        if None not in [side, product, tenor, entry, size, current]:
            new_trade = {
                "TradeId": str(uuid.uuid4()),
                "Side": side,
                "Product": product,
                "Tenor": tenor,
                "Entry": float(entry),
                "Size": float(size),
                "Current": float(current),
                "PnL": compute_pnl(entry, current, size, side),
                "Action": "",
            }
            trades.append(new_trade)

    # 2) Open trades updated (edit / action) - can only edit the cells that correspond to the "current" column
    elif triggered == "blotter-table":
        cleaned = []
        for t in (open_trades or []):
            action = (t.get("Action") or "").strip()
            if action == "wrong":
                # drop the row (bad entry)
                continue
            elif action == "close":
                # move to closed
                closed_trade = {
                    "TradeId": t.get("TradeId") or str(uuid.uuid4()),
                    "Side": t.get("Side"),
                    "Product": t.get("Product"),
                    "Tenor": t.get("Tenor"),
                    "Entry": float(t.get("Entry", 0)),
                    "Size": float(t.get("Size", 0)),
                    "closed": float(t.get("Current", t.get("Entry", 0))),
                    "RealisedPnL": compute_pnl(
                        t.get("Entry", 0), t.get("Current", t.get("Entry", 0)), t.get("Size", 0), t.get("Side", "Buy")
                    ),
                    "CloseDate": datetime.utcnow().isoformat(),
                    "CloseReason": t.get("CloseReason") or "Take Profit",
                    "Action": "",
                }
                closed = load_closed_trades()
                closed.append(closed_trade)
                save_closed_trades(closed)
                # don't add to open
                continue
            # recompute PnL and keep
            t["PnL"] = compute_pnl(t.get("Entry", 0), t.get("Current", 0), t.get("Size", 0), t.get("Side", "Buy"))
            t["Action"] = ""
            cleaned.append(t)
        trades = cleaned

    # 3) Closed trades updated (e.g., remove)
    elif triggered == "closed-trades-table":
        cleaned_closed = []
        for row in (closed_trades_state or []):
            if (row.get("Action") or "") == "remove":
                continue  # drop it
            row["Action"] = ""
            cleaned_closed.append(row)
        save_closed_trades(cleaned_closed)

    # persist open trades
    save_trades(trades)

    # totals
    live_pnl = sum(float(t.get("PnL", 0) or 0) for t in trades)  # open trades only
    closed_data = load_closed_trades()
    realised_total = sum(float(r.get("RealisedPnL", 0) or 0) for r in closed_data)
    book_total = live_pnl + realised_total  # Book = Live + Realised

    return (
        trades,
        f"Book PnL: {'{:,}'.format(round(book_total, 2))}",
        f"Live PnL: {'{:,}'.format(round(live_pnl, 2))}",
        closed_data,
        f"Total Realised PnL: {'{:,}'.format(round(realised_total, 2))}",
    )


# Dynamic options for the PnL Simulator trade selector
@app.callback(
    Output("trade-select", "options"),
    Output("trade-select", "value"),
    Input("tabs", "value"),
)

def refresh_trade_options(tab_value):
    # Rebuild trade dropdown whenever tab changes (ensures fresh list)
    trades = load_trades()
    options = [
        {"label": f"{t['Side']} {t['Product']} {t['Tenor']} @ {t['Entry']}", "value": i
        }
        for i, t in enumerate(trades)
    ]
    return options, None


@app.callback(
    Output("pnl-results", "children"),
    Input("trade-select", "value"),
    Input("input-bid", "value"),
    Input("input-offer", "value"),
    Input("input-hypo-exit", "value"),
)
def simulate_pnl(trade_index, bid, offer, hypo_exit):
    # Compute mark/exit/waiting/hypothetical PnL for the selected trade
    trades = load_trades()
    if trade_index is None or bid is None or offer is None:
        return "Please select a trade and enter both bid and offer."

    trade = trades[trade_index]
    entry = float(trade.get("Entry", 0))
    size = float(trade.get("Size", 0))
    side = trade.get("Side", "Buy")

    mid = round((float(bid) + float(offer)) / 2, 4) # mark at mid
    mark_pnl = compute_pnl(entry, mid, size, side)

    side_clean = str(side).strip().lower()

    # For a short position (sell), you lift (buy) the offer to exit. 
    # Conversely, for a long pos (buy), to hit (sell) the bid to exit
    if side_clean == "sell":
        exit_price = float(offer)
        exit_note = "(after lifting offer)"
        waiting_price = float(bid)  # join the bid

    elif side_clean == "buy":
        exit_price = float(bid)
        exit_note = "(after hitting bid)"
        waiting_price = float(offer)  # join the offer
    
    else:
        exit_price = None
        exit_note = ""
        waiting_price = None

    # Executable exit PnL v mark PnL (slippage)
    exit_pnl = compute_pnl(entry, exit_price, size, side) if exit_price is not None else None
    slippage = (exit_pnl - mark_pnl) if exit_pnl is not None else None

    # "Waiting game" PnL (join other side of market)
    waiting_game_pnl = compute_pnl(entry, waiting_price, size, side) if waiting_price is not None else None

    # Optional hypothetical exit PnL
    hypo_pnl = compute_pnl(entry, float(hypo_exit), size, side) if hypo_exit is not None else None

    return html.Div([
        html.P(f"📍 Entry: {entry} | Size: {size} | Side: {side}"),
        html.P(f"🔀 Mid Price: {mid}"),
        html.P(f"📊 Mark-to-Market PnL: {mark_pnl:,.2f}"),
        html.P(f"📉 Slippage (Based on Marks): {slippage:,.2f}" if slippage is not None else ""),
        html.P(
            f"💸 Exit PnL: {exit_pnl:,.2f} {exit_note} @ {exit_price}" if exit_pnl is not None else "❌ Exit PnL: Invalid"
        ),
        html.P(
            f"⏳ Waiting Game PnL: {waiting_game_pnl:,.2f} (join {'bid - wait to get hit' if side_clean == 'sell' else 'offer - wait to get lifted'} @ {waiting_price})"
            if waiting_game_pnl is not None
            else ""
        ),
        html.P(f"🎯 Hypothetical Exit PnL: {hypo_pnl:,.2f} (@ {hypo_exit})" if hypo_pnl is not None else ""),
    ], style={"fontWeight": "bold", "fontSize": "16px"})

# Spread calculator deployment 
@app.callback(
    Output("spread-output", "children"),
    Output("input-bid", "value"),
    Output("input-offer", "value"),
    Input("use-spread-toggle", "value"),
    State("leg1-bid", "value"),
    State("leg1-offer", "value"),
    State("leg2-bid", "value"),
    State("leg2-offer", "value"),
)
def compute_spread(toggle, leg1_bid, leg1_offer, leg2_bid, leg2_offer):
    # Compute synthetic spread:
    # Spread Bid = Leg1 bid - Leg2 offer
    # Spread Offer = Leg1 Offer - Leg2 bid
    # If toggle is on, auto-fill PnL inputs with spread market
    if None in [leg1_bid, leg1_offer, leg2_bid, leg2_offer]:
        return "Please input all four leg prices.", no_update, no_update

    spread_bid = round(float(leg1_bid) - float(leg2_offer), 4)
    spread_offer = round(float(leg1_offer) - float(leg2_bid), 4)
    msg = f"🧾 Spread Bid: {spread_bid} | Spread Offer: {spread_offer}"

    if toggle and ("use" in toggle):
        return msg, spread_bid, spread_offer
    else:
        return msg, no_update, no_update

if __name__ == "__main__":
    # Create empty files if they don't exist (first run safety)
    for path in (TRADE_FILE, CLOSED_TRADE_FILE):
        if not os.path.exists(path):
            _atomic_write(path, [])
    app.run(debug=True)