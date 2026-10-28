"""Local beta boundary. Raw inputs live only in a private, automatically removed temp dir."""
from pathlib import Path
from decimal import InvalidOperation
import csv
import json
import math
import tempfile

import compare_core

VERSION = "0.1.0-beta.1"
MAX_META_BYTES = 20_000
MAX_CSV_BYTES = 4_000_000
MAX_BODY_BYTES = 10_000_000
ROOT = Path(__file__).resolve().parent
CASES = {
    "cost": "費用条件を揃えると一致",
    "match": "許容差内で一致",
    "unresolved": "その他の差が残る",
    "accounting": "明細と申告の不整合",
    "context": "比較前提が異なる",
    "coverage": "対象日付が異なる",
}


class InputError(ValueError):
    def __init__(self, code, message, hint, side=None):
        super().__init__(code)
        self.code, self.message, self.hint, self.side = code, message, hint, side

    def as_dict(self):
        return {"code": self.code, "message": self.message,
                "hint": self.hint, "side": self.side}


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("DUPLICATE_JSON_KEY")
        obj[key] = value
    return obj


def strict_json(text, side=None):
    try:
        def finite_float(value):
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("NONFINITE_JSON")
            return number
        result = json.loads(text, object_pairs_hook=_unique_object, parse_float=finite_float,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NONFINITE_JSON")))
        pending = [result]
        while pending:
            value = pending.pop()
            if isinstance(value, str):
                value.encode("utf-8")
            elif isinstance(value, dict):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        return result
    except UnicodeError as exc:
        raise InputError("INVALID_UTF8", "JSON内にUTF-8として扱えない文字があります。", "入力ファイルをUTF-8で保存し直してください。", side) from exc
    except (ValueError, RecursionError) as exc:
        raise InputError("INVALID_JSON", "JSONを読み取れません。",
                         "二重引用符・カンマ・重複キーを確認してください。NaN / Infinity は使えません。", side) from exc


ERRORS = {
    "META_SCHEMA": ("メタデータの形式が違います。", "meta.json をJSONオブジェクトにし、schema_version を整数の 1 にしてください。"),
    "UNSUPPORTED_UNIT_OR_COST_MODEL": ("リターン単位または費用モデルが対象外です。", "return_unit=decimal、cost_model=entry_before_return_exit_after の明細を用意してください。"),
    "UNSUPPORTED_PORTFOLIO_CONVENTION": ("初期保有・最終清算の条件が対象外です。", "initial_position=0、terminal_liquidation=true の明細のみ対応します。"),
    "INVALID_COST_BPS": ("費用率が不正です。", "cost_bps を 0〜100 の有限数にしてください。1 bps は 0.01% です。"),
    "UNSUPPORTED_SIGNAL_LAG": ("申告されたシグナル遅延が対象外です。", "signal_lag_observations を 2〜250 の整数にしてください。宣言値だけでは遅延の実行は検証されません。"),
    "CSV_SCHEMA": ("CSVの列名または順序が違います。", "templates/returns.csv の8列を、列名・順序を変えずに使ってください。"),
    "MISSING_OR_EXTRA_FIELD": ("CSVに空欄・不足列・余分な列があります。", "各データ行を8列で埋め、不要な区切り文字を除いてください。"),
    "DUPLICATE_OR_UNSORTED_DATE": ("対象日付が重複・逆順、または開始評価日以前です。", "date を YYYY-MM-DD に揃え、valuation_start より後の厳密な昇順にしてください。"),
    "NONCANONICAL_SIGNAL_DATE": ("シグナル日付の形式が違います。", "signal_source_date を YYYY-MM-DD にしてください。"),
    "NONFINITE_NUMBER": ("数値に NaN または無限大があります。", "欠測を0で埋めず、元明細を確認して有限数を用意してください。"),
    "UNSUPPORTED_RETURN": ("−100%以下のリターンは対象外です。", "asset_return / gross_return / net_return は小数で -1 より大きい値が必要です。"),
    "UNSUPPORTED_EXPOSURE": ("保有率または売買回転率が対象外です。", "position は正確な 0 / 1、entry_turnover / exit_turnover は 0〜1 にしてください。"),
    "UNSUPPORTED_POSITION_BINARY_ONLY": ("部分保有は対象外です。", "position が数学的に正確な 0 または 1 の明細だけ対応します。近い値を丸めて合わせないでください。"),
    "TOO_MANY_ROWS": ("CSVの行数が上限を超えています。", "1組につき 2〜20,000 データ行で比較してください。"),
    "INSUFFICIENT_ROWS": ("CSVのデータ行が不足しています。", "ヘッダーを除いて2行以上必要です。"),
    "INPUT_TOO_LARGE": ("ファイルサイズが上限を超えています。", "UTF-8で meta.json は20,000 bytes、returns.csv は4,000,000 bytes 以下にしてください。"),
    "WEALTH_OVERFLOW": ("累積計算が数値の範囲を超えました。", "小数リターンの単位と元明細を確認してください。"),
}


def _core_error(exc, side):
    code = str(exc)
    if code.startswith("META_FIELD:"):
        key = code.split(":", 1)[1]
        return InputError("META_FIELD", "メタデータの必須項目が不正です。",
                          f"{key} を1〜300文字の文字列で指定してください。", side)
    if code in ERRORS:
        return InputError(code, *ERRORS[code], side)
    return InputError("INPUT_PARSE_ERROR", "日付・数値・CSVを読み取れません。",
                      "日付は実在する YYYY-MM-DD、数値は小数点形式を使ってください。INPUT_GUIDE.md と元の明細を照合してください。", side)


def validate_request(payload):
    if not isinstance(payload, dict) or set(payload) != {"a", "b"}:
        raise InputError("REQUEST_SCHEMA", "比較要求の形式が違います。", "a と b の2組を指定してください。")
    for side in ("a", "b"):
        entry = payload[side]
        if not isinstance(entry, dict) or set(entry) != {"meta", "csv"}:
            raise InputError("REQUEST_SCHEMA", "入力ファイルの組が違います。", "meta と csv の2つの文字列を指定してください。", side.upper())
        for key, limit in (("meta", MAX_META_BYTES), ("csv", MAX_CSV_BYTES)):
            if not isinstance(entry[key], str):
                raise InputError("REQUEST_SCHEMA", "ファイル内容が文字列ではありません。", "JSONオブジェクトではなく、ファイルの生テキストを指定してください。", side.upper())
            try:
                size = len(entry[key].encode("utf-8"))
            except UnicodeError as exc:
                raise InputError("INVALID_UTF8", "UTF-8として扱えない文字があります。", "入力ファイルをUTF-8で保存し直してください。", side.upper()) from exc
            if size > limit:
                raise InputError("INPUT_TOO_LARGE", f"{key} のサイズが上限を超えています。", f"UTF-8で {limit:,} bytes 以下にしてください。", side.upper())


def validate_result_numbers(result):
    """Reject nonfinite values anywhere in the core result before JSON/HTML export."""
    pending = [result]
    while pending:
        value = pending.pop()
        if isinstance(value, float) and not math.isfinite(value):
            raise InputError("NONFINITE_RESULT", "比較結果が数値の範囲を超えました。",
                             "累積値またはその差を有限数で表せません。小数リターンの単位と元明細を確認してください。")
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend(value)


def compare_texts(payload):
    """Validate four raw strings; call the unchanged core and delete temp files on all exits."""
    validate_request(payload)
    with tempfile.TemporaryDirectory(prefix="quant-compare-") as temporary:
        runs = []
        for side in ("a", "b"):
            entry = payload[side]
            strict_json(entry["meta"], side.upper())
            directory = Path(temporary, side)
            directory.mkdir()
            (directory / "meta.json").write_text(entry["meta"], encoding="utf-8")
            (directory / "returns.csv").write_text(entry["csv"], encoding="utf-8")
            try:
                runs.append(compare_core.load_run(directory))
            except (ValueError, InvalidOperation, OverflowError, csv.Error) as exc:
                raise _core_error(exc, side.upper()) from exc
        try:
            result = compare_core.compare(*runs)
        except (ValueError, OverflowError) as exc:
            raise _core_error(exc, None) from exc
        validate_result_numbers(result)
        return result


def read_pair(a, b):
    payload = {}
    for side, directory in (("a", a), ("b", b)):
        entry = {}
        for key, filename, limit in (("meta", "meta.json", MAX_META_BYTES), ("csv", "returns.csv", MAX_CSV_BYTES)):
            try:
                with Path(directory, filename).open("rb") as handle:
                    raw = handle.read(limit + 1)
                if len(raw) > limit:
                    raise InputError("INPUT_TOO_LARGE", *ERRORS["INPUT_TOO_LARGE"], side.upper())
                entry[key] = raw.decode("utf-8")
            except UnicodeError as exc:
                raise InputError("INVALID_UTF8", "ファイルがUTF-8ではありません。", "UTF-8で保存し直してください。", side.upper()) from exc
            except OSError as exc:
                raise InputError("INPUT_FILE_UNREADABLE", "入力ファイルを開けません。", "指定フォルダに meta.json と returns.csv があり、読み取り可能か確認してください。", side.upper()) from exc
        payload[side] = entry
    return payload


def sample_payload(case):
    if case not in CASES:
        raise InputError("UNKNOWN_SAMPLE", "サンプルが見つかりません。", "画面にあるサンプルを選んでください。")
    return read_pair(ROOT / "samples" / case / "A", ROOT / "samples" / case / "B")
