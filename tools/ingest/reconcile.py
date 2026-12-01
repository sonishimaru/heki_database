#!/usr/bin/env python3
"""自動実行の生成物を、実行中に他が押した内容と突き合わせて統合する。

取り込みは 1 時間かかることがあり、その間に別の実行（push トリガや日次）が
先にコミットしてしまうと、最後の rebase が characters_auto.yaml で必ず衝突する。
生成物は行単位でマージできる種類のファイルではないので、rebase に任せず
「id 単位の集合演算」でここで解決する。

  python3 tools/ingest/reconcile.py <保存しておいた自分の出力ディレクトリ>

作業ツリー側（＝リモート最新）のファイルへ、自分の出力を id 単位で上書き統合する。
同じ id が両方にある場合は analysis.date が新しい方を採り、同日なら要素数が多い方を残す。

81巡目に、この統合が長い実行の成果を静かに巻き戻していたのが分かった。
全件取り直し（3 時間）が image.media を 993 件に入れて 10:11 にコミットした
3 分後、12 件だけ処理した日次の実行がそのうち 973 件を消した。日次の側は
取り直しが始まる前にチェックアウトしていたので、自分が触っていない 1,047 件
については古い写しを持っていた。それを「自分の出力」として丸ごと提出し、
analysis.date も要素数も同じだったので、同日の決着で自分（古い方）が勝った。

直し方は決着の仕方ではなく、提出する範囲のほう。実行の権限はその回が実際に
処理した id にしか及ばない。auto.py が last_run.yaml へ「処理した id」を
書くので、それを読んで自分の出力をその id に絞る。古い版の last_run.yaml に
その項目は無いので、無ければ従来どおり全件を提出する（壊さないため）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ROOT = common.ROOT
TARGETS = ("data/characters_auto.yaml", "data/suggestions.yaml")


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as err:
        print(f"  警告: {path} を読めません（{err.__class__.__name__}）。空として扱います。")
        return []


def depth(entry: dict) -> int:
    """記録が持っている情報の量。日付も要素数も同じときの最後の決め手。

    81巡目に足した。image.media のように項目が増えたとき、日付と要素数だけ
    では新旧が区別できず、古い写しが勝って項目が消えていた。
    """
    n = len(entry)
    for key in ("image", "analysis"):
        n += len(entry.get(key) or {})
    return n


def newer(a: dict, b: dict) -> dict:
    """同じ id の 2 件から残す方を選ぶ。新しい分析日、同日なら要素数の多い方。"""
    da = (a.get("analysis") or {}).get("date", "") or a.get("date", "")
    db = (b.get("analysis") or {}).get("date", "") or b.get("date", "")
    if da != db:
        return a if da > db else b
    la, lb = len(a.get("elements") or []), len(b.get("elements") or [])
    if la != lb:
        return a if la > lb else b
    # 日付も要素数も同じ。情報の多い方を残す。同じならどちらでも同じ内容。
    return a if depth(a) >= depth(b) else b


def processed_ids(saved: Path) -> set[str] | None:
    """その回が実際に処理した id。分からなければ None（従来どおり全件提出）。"""
    path = saved / "last_run.yaml"
    if not path.exists():
        return None
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None
    raw = payload.get("処理した id") if isinstance(payload, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return None
    return set(raw.split())


def union(mine: list[dict], theirs: list[dict], only: set[str] | None = None) -> list[dict]:
    merged = {e["id"]: e for e in theirs if e.get("id")}
    for entry in mine:
        cid = entry.get("id")
        if not cid:
            continue
        # この回が触っていない id は、相手（リモート最新）のものを信じる。
        # 自分が持っているのは実行開始時の古い写しなので、提出してはいけない。
        if only is not None and cid not in only and cid in merged:
            continue
        merged[cid] = newer(entry, merged[cid]) if cid in merged else entry
    return [merged[k] for k in sorted(merged)]


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("使い方: reconcile.py <自分の出力を保存したディレクトリ>")
    saved = Path(sys.argv[1])

    for rel in TARGETS:
        target = ROOT / rel
        backup = saved / Path(rel).name
        if not backup.exists():
            continue
        mine, theirs = load(backup), load(target)
        # suggestions.yaml も同じ理由で絞る。こちらも id を鍵にした全件ファイルで、
        # 触っていない id の古い写しを提出すれば同じように巻き戻る。
        only = processed_ids(saved)
        merged = union(mine, theirs, only)
        if only is not None:
            print(f"  この回が処理した id: {len(only)} 件（それ以外は相手のものを残す）")
        header = "\n".join(
            line for line in backup.read_text(encoding="utf-8").splitlines()
            if line.startswith("#")
        )
        if rel.endswith("characters_auto.yaml"):
            body = "\n".join(common.emit_character_yaml(e) for e in merged)
        else:
            body = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False, default_flow_style=False)
        target.write_text(header + "\n" + body, encoding="utf-8")
        print(f"  統合: {rel}（自分 {len(mine)} 件 + 相手 {len(theirs)} 件 → {len(merged)} 件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
