"""Compare two local input directories without overwriting existing results."""
from pathlib import Path
import argparse
import json
import sys

from beta_service import InputError, compare_texts, read_pair
from result_report import render_report


def main(argv=None):
    parser = argparse.ArgumentParser(description="日次long/cash明細をローカル比較。既存の出力フォルダは上書きしません。")
    parser.add_argument("a", type=Path, help="Aの meta.json / returns.csv があるフォルダ")
    parser.add_argument("b", type=Path, help="Bの meta.json / returns.csv があるフォルダ")
    parser.add_argument("--out", required=True, type=Path, help="まだ存在しない出力フォルダ")
    args = parser.parse_args(argv)
    try:
        if args.out.exists() or args.out.is_symlink():
            raise InputError("OUTPUT_EXISTS", "出力先は既に存在します。", "新しいフォルダ名を --out に指定してください。")
        result = compare_texts(read_pair(args.a, args.b))
        json_text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        report_text = render_report(result)
        args.out.mkdir(exist_ok=False)
        with (args.out / "result.json").open("x", encoding="utf-8") as handle:
            handle.write(json_text)
        with (args.out / "report.html").open("x", encoding="utf-8") as handle:
            handle.write(report_text)
    except InputError as exc:
        print(json.dumps({"ok": False, "error": exc.as_dict()}, ensure_ascii=False), file=sys.stderr)
        return 2
    except OSError:
        print("OUTPUT_IO_ERROR: 入出力に失敗しました。権限・空き容量と出力先を確認してください。作成途中の結果がある場合は保持しています。", file=sys.stderr)
        return 3
    print(result["verdict"])
    print("result.json / report.html を保存しました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
