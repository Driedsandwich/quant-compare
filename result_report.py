"""Escaped, standalone HTML report; no scripts, remote fonts, or external resources."""
from html import escape
from decimal import Decimal
import json
import math

VERDICTS = {
    "MATCH_WITHIN_TOLERANCE": ("許容差内で一致", "メタデータ差と共通の誤りは別途確認してください。一致は戦略の正しさを証明しません。"),
    "COST_CONDITION_RECONCILED": ("費用条件を揃えると数値差が消える", "宣言した費用条件と元コードの実装を確認してください。唯一の根本原因を確定した結果ではありません。"),
    "UNRESOLVED_DIFFERENCES": ("その他の差が残る", "最初に差が出る日・列と、メタデータの差を元データと元コードで照合してください。"),
    "INPUT_INCONSISTENT": ("明細と申告に不整合", "A / B の入力上の問題を確認し、元の明細または申告を修正して再比較してください。"),
    "CONTEXT_MISMATCH": ("比較前提が異なる", "対象資産・通貨・暦・価格定義・開始評価日が同じ組を用意してください。"),
    "COVERAGE_MISMATCH": ("対象日付が異なる", "日付の欠落と対象期間を確認してください。自動の補間・内側結合は行いません。"),
}
ISSUES = {
    "ENTRY_TURNOVER": "期首の保有変更と entry_turnover が不一致",
    "EXIT_TURNOVER": "最終清算と exit_turnover が不一致",
    "GROSS_ACCOUNTING": "position × asset_return と gross_return が不一致",
    "NET_COST_ACCOUNTING": "申告費用モデルと net_return が不一致",
    "SIGNAL_DATE_NOT_BEFORE_RETURN_END": "シグナル日付がリターン終了日より前ではない",
    "UNSUPPORTED_POSITION_BINARY_ONLY": "保有率が正確な 0 / 1 ではない",
}


def esc(value):
    return escape(str(value), quote=True)


def value_text(value):
    return esc(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))


def percent_text(value):
    """Format a finite return as percent without overflowing the presentation scale."""
    if not math.isfinite(value):
        raise ValueError("NONFINITE_RESULT")
    scaled = value * 100
    if math.isfinite(scaled):
        return esc(format(scaled, ".12g")) + "%"
    return esc(format(Decimal(str(value)).scaleb(2), ".12g")) + "%"


def table(headers, rows):
    return "<div class='scroll'><table><thead><tr>" + "".join("<th scope='col'>" + esc(h) + "</th>" for h in headers) + "</tr></thead><tbody>" + "".join("<tr>" + "".join("<td>" + cell + "</td>" for cell in row) + "</tr>" for row in rows) + "</tbody></table></div>"


def render_report(result):
    verdict = result["verdict"]
    title, next_step = VERDICTS[verdict]
    labels = result["labels"]
    sections = ["<section><h2>判定</h2><p class='verdict'>" + esc(title) + "</p><p><code>" + esc(verdict) + "</code></p><p>" + esc(result["explanation"]) + "</p><p><strong>次に確認すること：</strong>" + esc(next_step) + "</p></section>"]
    sections.append("<section><h2>比較した明細</h2>" + table(["組", "ラベル", "データ行数"], [["A", esc(labels[0]), esc(result["rows_count"][0])], ["B", esc(labels[1]), esc(result["rows_count"][1])]]) + "<p>日次絶対許容差：<code>" + esc(result["tolerance_absolute"]) + "</code>（小数リターン等）</p></section>")
    if "totals" in result:
        totals = result["totals"]
        sections.append("<section><h2>累積値</h2><p>期間：" + esc(result["period"][0]) + " 〜 " + esc(result["period"][1]) + "</p>" + table(["項目", "値"], [["A の累積 net_return", percent_text(totals["A"])], ["B の累積 net_return", percent_text(totals["B"])], ["B − A", esc(format(totals["B_minus_A_pp"], ".12g")) + " パーセントポイント"]]) + "<p>各日の (1 + net_return) を乗じて1を引いた値です。利益予測ではありません。</p></section>")
    else:
        sections.append("<section><h2>累積値</h2><p>入力不整合・比較前提・対象日付の確認が先のため、この判定では累積値を算出していません。</p></section>")
    metadata = result.get("metadata_differences", {})
    sections.append("<section><h2>メタデータの差</h2>" + (table(["項目", "A", "B"], [[esc(k), value_text(v[0]), value_text(v[1])] for k, v in metadata.items()]) if metadata else "<p>ラベルを除く申告内容の差はありません。</p>") + "</section>")
    differences = result.get("field_differences")
    sections.append("<section><h2>明細の列ごとの差</h2>" + (table(["列", "相違日数", "最初の相違日"], [[esc(k), esc(v["count"]), esc(v["first_date"] or "—")] for k, v in differences.items()]) if differences is not None else "<p>前提の確認が先のため、列ごとの比較は保留です。</p>") + "</section>")
    issue_rows = [[esc(side), esc(i["date"]), esc(i["code"]), esc(ISSUES.get(i["code"], "入力明細を確認してください"))] for side, issues in result["input_issues"].items() for i in issues]
    sections.append("<section><h2>入力上の問題</h2>" + (table(["組", "日付", "コード", "確認内容"], issue_rows) if issue_rows else "<p>実装した日次の算術・日付検査で不整合は検出されませんでした。元コードや取引時刻を検証した意味ではありません。</p>") + "</section>")
    if "counterfactual" in result:
        cf = result["counterfactual"]
        sections.append("<section><h2>費用条件を置き換えた確認</h2><p>" + esc(cf["change"]) + "（" + esc(cf["cost_bps"]) + " bps）。確認回数：" + esc(cf["runs"]) + " 回。</p><p>置換後累積値：" + percent_text(cf["total_return"]) + " ／ 日次の最大残差：" + esc(format(cf["max_daily_residual"], ".12g")) + "</p></section>")
    sections.append("<section><h2>この比較の範囲と限界</h2><p>" + esc(result["scope"]) + "</p><ul>" + "".join("<li>" + esc(item) + "</li>" for item in result["limits"]) + "<li>将来の収益、投資助言、戦略の有効性、第三者による監査・検出精度を示すものではありません。</li><li>入力はローカル処理し、一時ファイルは処理終了時に削除します。明示的に保存した結果にはラベル・申告内容の差が含まれます。</li></ul></section>")
    return "<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><meta name='referrer' content='no-referrer'><title>計算明細の比較レポート</title><style>body{margin:0;background:#f5f4ef;color:#1e292a;font:16px/1.7 system-ui,sans-serif}main{max-width:960px;margin:auto;padding:32px 20px}section{background:white;border:1px solid #d9ded9;border-radius:12px;padding:22px;margin:18px 0}h1{font-size:28px}h2{font-size:20px;margin-top:0}.verdict{font-size:24px;font-weight:700}table{width:100%;border-collapse:collapse;text-align:left}th,td{border-bottom:1px solid #ddd;padding:10px;vertical-align:top;overflow-wrap:anywhere}code{overflow-wrap:anywhere}.scroll{overflow:auto}p{overflow-wrap:anywhere}footer{color:#54605e}@media print{body{background:white}section{break-inside:avoid}}</style></head><body><main><h1>計算明細の比較レポート</h1><p>Quant Compare · 無料ローカルβ · 0.1.0-beta.1</p>" + "".join(sections) + "<footer>開示された日次・単一資産・保有率0 / 1のlong/cash明細のみが対象です。</footer></main></body></html>"
