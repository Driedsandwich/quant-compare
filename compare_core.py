"""日次long/cashの開示済み計算明細を比較する。通信・任意コード実行なし。"""
from pathlib import Path
from datetime import date
from decimal import Decimal
import argparse
import csv
import json
import math

TOL = 1e-10  # 日次の小数リターン等の絶対許容差。結果を見て変更しない。
COLUMNS = ["date", "asset_return", "position", "gross_return", "net_return",
           "entry_turnover", "exit_turnover", "signal_source_date"]
NUMBERS = COLUMNS[1:7]
CONTEXT = ["instrument", "currency", "calendar", "price_basis", "valuation_start"]


def close(a, b):
    return abs(a-b) <= TOL


def modeled_net(row, bps):
    fee = bps / 10000
    return ((1-row["entry_turnover"]*fee)*(1+row["gross_return"])
            *(1-row["exit_turnover"]*fee)-1)


def wealth(returns):
    total = 1.0
    for r in returns:
        total *= 1+r
        if not math.isfinite(total):
            raise ValueError("WEALTH_OVERFLOW")
    return total-1


def load_run(directory):
    """受領済みの固定CSV/JSONのみを読む。パスやコードをメタデータから実行しない。"""
    directory = Path(directory)
    for name, size in [("meta.json", 20000), ("returns.csv", 4_000_000)]:
        if (directory/name).stat().st_size > size:
            raise ValueError("INPUT_TOO_LARGE")
    meta = json.loads((directory/"meta.json").read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or type(meta.get("schema_version")) is not int or meta["schema_version"] != 1:
        raise ValueError("META_SCHEMA")
    for key in CONTEXT + ["label", "data_id", "code_id", "evaluation_period_status", "search_history_status"]:
        if not isinstance(meta.get(key), str) or not 1 <= len(meta[key]) <= 300:
            raise ValueError("META_FIELD:"+key)
    if meta.get("return_unit") != "decimal" or meta.get("cost_model") != "entry_before_return_exit_after":
        raise ValueError("UNSUPPORTED_UNIT_OR_COST_MODEL")
    if type(meta.get("initial_position")) not in (int, float) or meta["initial_position"] != 0 or meta.get("terminal_liquidation") is not True:
        raise ValueError("UNSUPPORTED_PORTFOLIO_CONVENTION")
    bps = meta.get("cost_bps")
    if type(bps) not in (int, float) or not math.isfinite(bps) or not 0 <= bps <= 100:
        raise ValueError("INVALID_COST_BPS")
    lag = meta.get("signal_lag_observations")
    if type(lag) is not int or not 2 <= lag <= 250:
        raise ValueError("UNSUPPORTED_SIGNAL_LAG")
    previous_day = date.fromisoformat(meta["valuation_start"])
    rows = []
    with (directory/"returns.csv").open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != COLUMNS:
            raise ValueError("CSV_SCHEMA")
        for raw in reader:
            if None in raw or any(v is None or v == "" for v in raw.values()):
                raise ValueError("MISSING_OR_EXTRA_FIELD")
            day = date.fromisoformat(raw["date"])
            if raw["date"] != day.isoformat() or day <= previous_day:
                raise ValueError("DUPLICATE_OR_UNSORTED_DATE")
            source_day = date.fromisoformat(raw["signal_source_date"])
            if raw["signal_source_date"] != source_day.isoformat():
                raise ValueError("NONCANONICAL_SIGNAL_DATE")
            row = {k:float(raw[k]) for k in NUMBERS}
            if any(not math.isfinite(v) for v in row.values()):
                raise ValueError("NONFINITE_NUMBER")
            if any(row[k] <= -1 for k in ["asset_return", "gross_return", "net_return"]):
                raise ValueError("UNSUPPORTED_RETURN")
            if any(not 0 <= row[k] <= 1 for k in ["position", "entry_turnover", "exit_turnover"]):
                raise ValueError("UNSUPPORTED_EXPOSURE")
            # 許容差やfloat丸めで部分保有を0/1へ吸収しない。
            if Decimal(raw["position"]) not in (0, 1):
                raise ValueError("UNSUPPORTED_POSITION_BINARY_ONLY")
            rows.append({**row, "date":day.isoformat(), "signal_source_date":source_day.isoformat()})
            previous_day = day
            if len(rows) > 20000:
                raise ValueError("TOO_MANY_ROWS")
    if len(rows) < 2:
        raise ValueError("INSUFFICIENT_ROWS")
    return {"meta":meta, "rows":rows}


def issues(run):
    found = []
    previous_position = 0.0
    for i, row in enumerate(run["rows"]):
        if row["position"] not in (0, 1):
            found.append({"date":row["date"], "code":"UNSUPPORTED_POSITION_BINARY_ONLY"})
            continue
        expected_exit = row["position"] if i == len(run["rows"])-1 else 0.0
        checks = {
            "ENTRY_TURNOVER": close(row["entry_turnover"], abs(row["position"]-previous_position)),
            "EXIT_TURNOVER": close(row["exit_turnover"], expected_exit),
            "GROSS_ACCOUNTING": close(row["gross_return"], row["position"]*row["asset_return"]),
            "NET_COST_ACCOUNTING": close(row["net_return"], modeled_net(row, run["meta"]["cost_bps"])),
            "SIGNAL_DATE_NOT_BEFORE_RETURN_END": row["signal_source_date"] < row["date"],
        }
        found.extend({"date":row["date"], "code":code} for code, ok in checks.items() if not ok)
        previous_position = row["position"]
    return found


def compare(a, b):
    """費用差の反実仮想は1回だけ。根本原因や投資上の正しさは推定しない。"""
    result = {
        "schema_version":1, "labels":[a["meta"]["label"], b["meta"]["label"]],
        "tolerance_absolute":TOL, "rows_count":[len(a["rows"]),len(b["rows"])],
        "scope":"保有率0または1のみの開示された日次明細の比較。部分保有は対象外。顧客実績・未見精度・戦略の有効性を示さない。",
        "limits":["メタデータの申告内容や元コードとの一致は別途確認が必要。",
                  "時刻・公表遅延・過去版データは検証せず、日付検査だけで将来情報混入なしと判定しない。",
                  "費用条件による数値の説明と、不一致の唯一の根本原因の確定は別。"],
        "metadata_differences":{k:[a["meta"].get(k), b["meta"].get(k)]
                                for k in sorted(set(a["meta"]) | set(b["meta"]))
                                if k != "label" and a["meta"].get(k) != b["meta"].get(k)},
        "input_issues":{"A":issues(a), "B":issues(b)},
    }
    if any(result["input_issues"].values()):
        return {**result,"verdict":"INPUT_INCONSISTENT","explanation":"明細と申告条件が整合しないため、原因の帰属を保留。"}
    if any(a["meta"][k] != b["meta"][k] for k in CONTEXT):
        return {**result,"verdict":"CONTEXT_MISMATCH","explanation":"対象・通貨・暦・価格定義・開始評価日のいずれかが異なり、同条件比較を保留。"}
    if [r["date"] for r in a["rows"]] != [r["date"] for r in b["rows"]]:
        return {**result,"verdict":"COVERAGE_MISMATCH","explanation":"日付集合が異なる。内側結合や補間で差を隠さず、比較を保留。"}
    differences = {}
    for k in NUMBERS + ["signal_source_date"]:
        bad = [x["date"] for x,y in zip(a["rows"],b["rows"])
               if (x[k] != y[k] if k == "signal_source_date" else not close(x[k],y[k]))]
        differences[k] = {"count":len(bad), "first_date":bad[0] if bad else None}
    total_a = wealth(r["net_return"] for r in a["rows"])
    total_b = wealth(r["net_return"] for r in b["rows"])
    result.update({"period":[a["rows"][0]["date"],a["rows"][-1]["date"]],
                   "field_differences":differences,
                   "totals":{"A":total_a,"B":total_b,"B_minus_A_pp":100*(total_b-total_a)}})
    if not any(v["count"] for v in differences.values()):
        return {**result,"verdict":"MATCH_WITHIN_TOLERANCE","explanation":"明細は許容差内で一致。メタデータ差や両方に共通する誤りを否定するものではない。"}
    non_cost = ["asset_return","position","gross_return","entry_turnover","exit_turnover","signal_source_date"]
    if (not any(differences[k]["count"] for k in non_cost)
            and a["meta"]["cost_bps"] != b["meta"]["cost_bps"]
            and set(result["metadata_differences"]) <= {"cost_bps"}):
        rebuilt = [modeled_net(r,a["meta"]["cost_bps"]) for r in b["rows"]]
        residual = max(abs(x-y["net_return"]) for x,y in zip(rebuilt,a["rows"]))
        result["counterfactual"] = {"change":"Bの費用だけをAの条件に置換",
                                     "cost_bps":a["meta"]["cost_bps"],
                                     "total_return":wealth(rebuilt),
                                     "max_daily_residual":residual,"runs":1}
        if residual <= TOL:
            return {**result,"verdict":"COST_CONDITION_RECONCILED","explanation":"開示された明細の範囲では、費用条件の差を揃えると数値差が消える。"}
    return {**result,"verdict":"UNRESOLVED_DIFFERENCES","explanation":"費用以外の明細・申告条件にも差がある。差分だけでは根本原因を断定できない。"}


def main():
    parser = argparse.ArgumentParser(description="ローカルの二つの計算明細を比較")
    parser.add_argument("a",type=Path)
    parser.add_argument("b",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    result = compare(load_run(args.a),load_run(args.b))
    # 既存結果を上書きしない。受付・契約の判定や外部操作は実行しない。
    with args.out.open("x",encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write("\n")
    print(result["verdict"])


if __name__ == "__main__":
    main()
