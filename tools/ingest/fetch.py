#!/usr/bin/env python3
"""公開の検索可能なリソースからキャラクターの素材を取得し、work/sources/ に保存する。

取得はここで終わり。判定は後段（merge.py / facts.py / classify.py）が行う。
標準ライブラリのみで動く。

  # AniList: キャラクター検索（プロフィール文＋公式画像）
  python3 tools/ingest/fetch.py anilist "Anya Forger" --download-image

  # Danbooru: キャラクタータグの関連タグ集計（外見の群衆合意）
  python3 tools/ingest/fetch.py danbooru anya_(spy_x_family)

  # 任意ページ: アニメ公式サイトのキャラページ、pixiv百科事典など（1ページ単位）
  python3 tools/ingest/fetch.py page "https://dic.pixiv.net/a/記事名"

マナー:
- 1 ページ・1 クエリ単位で取得し、巡回（クロール）はしない。
- 取得物は work/（gitignore 済み）にのみ置き、リポジトリへは再配布しない。
  データベースに入るのは抽出した「事実」と出典 URL だけ。
- 連続取得するときは間隔を空ける（既定で 1 秒スリープ）。
"""

from __future__ import annotations

import argparse
import difflib
import html as html_mod
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SOURCES = Path("work/sources")
UA = "heki-database/1.0 (personal research; single-page fetch)"

ANILIST_QUERY = """
query ($search: String) {
  Character(search: $search) {
    id
    name { full native }
    image { large }
    description
    dateOfBirth { year month day }
    age
    gender
    media(perPage: 5, sort: POPULARITY_DESC) {
      nodes { title { romaji native } startDate { year } type }
    }
    siteUrl
  }
}
"""


# 429（Too Many Requests）は「落ちている」ではなく「速すぎる」なので、
# 待って同じ要求をやり直す。2026-11-14 の巡回で 12 件のうち 8 件がこれで
# 落ちた。related_tag は重い集計で、tags.json は同時に応答していたから、
# この経路だけに絞りが掛かっていた。間隔 2 秒で何ヶ月も通っていたのに
# 急に出たので、前日に 811 件の取り直しと逆引きを続けて回したことで
# 枠を使い切ったのだと思う。
RETRY_STATUS = {429, 502, 503, 504}
RETRY_WAITS = (15, 45, 90)


def http(url: str, data: bytes | None = None, content_type: str | None = None) -> bytes:
    headers = {"User-Agent": UA}
    if content_type:
        headers["Content-Type"] = content_type
    last = ""
    for attempt, wait in enumerate((*RETRY_WAITS, None)):
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")[:300]
            last = f"HTTP {err.code}: {url}\n{body}"
            if err.code not in RETRY_STATUS or wait is None:
                raise SystemExit(last)
            # Retry-After が来ていればそれに従う。無ければ段階的に待つ。
            try:
                wait = max(wait, int(err.headers.get("Retry-After", 0)))
            except (TypeError, ValueError):
                pass
            # stdout に出す。auto.py の try_fetch は stderr=PIPE で受け取って
            # 成功時は捨てるので、stderr に書くと再試行が走ったこと自体が
            # 記録に残らない。56巡目に入れた再試行の効果を 62巡目の全件
            # 取り直し（3 時間）で確かめようとして、ログに 1 行も出ていない
            # ことに気付いた。「制限が出なかった」のか「出たが吸収した」のかを
            # 区別できないままだった。
            print(f"  HTTP {err.code}。{wait} 秒待って {attempt + 2} 回目を試します")
            time.sleep(wait)
        except urllib.error.URLError as err:
            raise SystemExit(f"接続できません: {url}（{err.reason}）ネットワーク制限のある環境では手元のマシンで実行してください。")
    raise SystemExit(last)


def save(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"→ {path}")


def cmd_anilist(args) -> int:
    payload = json.dumps({"query": ANILIST_QUERY, "variables": {"search": args.search}}).encode()
    raw = json.loads(http("https://graphql.anilist.co", payload, "application/json"))
    character = (raw.get("data") or {}).get("Character")
    if not character:
        raise SystemExit(f"AniList にキャラクターが見つかりません: {args.search}")

    slug = common.slugify(character["name"]["full"] or args.search)
    out_path = Path(args.out) if args.out else SOURCES / f"anilist_{slug}.json"
    out = {
        "source": "anilist",
        "url": character.get("siteUrl"),
        "fetched_at": time.strftime("%Y-%m-%d"),
        "name": character["name"],
        "age": character.get("age"),
        "gender": character.get("gender"),
        "birthday": character.get("dateOfBirth"),
        "description": character.get("description"),
        "media": [
            {"title": n["title"], "year": (n.get("startDate") or {}).get("year"), "type": n.get("type")}
            for n in (character.get("media") or {}).get("nodes", [])
        ],
        "image": (character.get("image") or {}).get("large"),
    }
    save(out_path, json.dumps(out, ensure_ascii=False, indent=2))

    if args.download_image and out["image"]:
        time.sleep(args.sleep)
        image_bytes = http(out["image"])
        ext = Path(urllib.parse.urlparse(out["image"]).path).suffix or ".jpg"
        image_path = Path("work/art") / f"anilist_{slug}{ext}"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(image_bytes)
        print(f"→ {image_path}（tagger.py にかける公式画像）")
    return 0


def tag_candidates(tag: str, sleep: float) -> list[str]:
    """名前が違うとき、実在する近い名前を探して並べる。

    綴りを当てに行って落とした人物が何人もいる。坂本・田中・山田・太田は
    「推測できない」として外し、馬渕洸とオカルンも綴りの当てが無くて
    外した。手元の環境から Danbooru は引けない（DNS で止まる）ので、
    名前を調べられるのはこの runner だけ。候補をログに出せば当てに行く
    必要がなくなる。

    tag を _ で割り、長い成分 2 つで引く。成分ごとに二通り引いて、
    結果は混ぜずに別の組として出す。部分一致（*part*）は人気順でしか
    取れないので作例の少ないカッコ付きが落ちる。カッコ付きを狙って
    part_(* も引いたのに、同じ並べ替えに混ぜてしまったので、またしても
    上位 6 件から落ちて sophie-hatter の候補が一字も変わらなかった。
    狙って引いたものを狙って出す。失敗したときだけ呼ぶ。
    """
    parts = sorted({p for p in tag.split("_") if len(p) >= 4}, key=len, reverse=True)[:2]
    broad: dict[str, int] = {}
    bracket: dict[str, int] = {}
    for part in parts:
        for pattern, limit, bucket in (
            (f"*{part}*", 20, broad),
            (f"{part}_(*", 20, bracket),
        ):
            time.sleep(sleep)
            url = "https://danbooru.donmai.us/tags.json?" + urllib.parse.urlencode(
                {
                    "search[name_matches]": pattern,
                    "search[category]": 4,
                    "search[order]": "count",
                    "limit": limit,
                }
            )
            try:
                rows = json.loads(http(url))
            except SystemExit:
                continue
            for row in rows:
                name = row.get("name")
                if name and name != tag:
                    bucket[name] = row.get("post_count") or 0

    # 部分一致のほうは並べ方が一つでは足りない。作例数順だと zenin_maki の
    # とき *maki* の上位が makima・nishikino_maki・uzumaki_naruto・tatsumaki・
    # makise_kurisu で埋まり zen'in_maki が落ちた。綴りの近さ順だと長い名前が
    # 下に来る。両方の上位を並べる。
    def closeness(name: str) -> float:
        return difflib.SequenceMatcher(None, tag, name).ratio()

    near = sorted(broad, key=lambda n: -closeness(n))[:3]
    many = [n for n in sorted(broad, key=lambda n: -broad[n]) if n not in near][:3]
    out = []
    if near or many:
        shown = [f"{n}（作例 {broad[n]}）" for n in near + many]
        out.append("似た名前: " + "、".join(shown))
    if bracket:
        # ここを 4 件で切っていたせいで、ハウルの動く城のソフィーが
        # 入っているかどうか分からないまま二度も回した。狙って引いた
        # 組は狭いので、件数を出して取りこぼしが分かるようにする。
        ranked = sorted(bracket, key=lambda n: -bracket[n])
        shown = [f"{n}（作例 {bracket[n]}）" for n in ranked[:8]]
        rest = f"、ほか {len(ranked) - 8} 件" if len(ranked) > 8 else ""
        out.append("カッコ付き: " + "、".join(shown) + rest)
    return out


def no_related_reason(tag: str, sleep: float) -> str:
    """related_tags が空のとき、その理由を分けて返す。

    空になる理由は一つではない。そのタグが無いか、改名されて別名に
    なったか、あっても solo の作例が集計に足りないか。前は全部に
    「タグ名を確認してください」と出していたので、綴りの当てを 7 件分
    探す羽目になった。

    tags.json を引いて作例数を見る。作例 0 件のタグは行だけが残って
    いるので「ある」と言ってはいけない。そこで tag_aliases.json も
    引く。Danbooru の改名は別名として記録されるので、正しい名前が
    そのまま返る。これまで改名に 4 件（星野アイ・アクセラレータ・
    ルパン三世・飛影）当たって毎回手で探していたのが要らなくなる。
    失敗したときだけ引くので、通常の取得は重くならない。
    """

    def get(url: str):
        time.sleep(sleep)
        try:
            return json.loads(http(url))
        except SystemExit as err:
            return err

    rows = get(
        "https://danbooru.donmai.us/tags.json?"
        + urllib.parse.urlencode({"search[name]": tag, "limit": 1})
    )
    if isinstance(rows, SystemExit):
        return f"関連タグが空です。タグの有無は確かめられませんでした: {tag}（{rows}）"
    count = (rows[0].get("post_count") or 0) if rows else 0
    if count > 0:
        return (
            f"タグはあります（作例 {count} 件）が、solo の関連タグが集計できません: {tag}。"
            "綴りではなく作例の少なさが原因です"
        )

    aliases = get(
        "https://danbooru.donmai.us/tag_aliases.json?"
        + urllib.parse.urlencode(
            {"search[antecedent_name]": tag, "search[status]": "active", "limit": 1}
        )
    )
    if isinstance(aliases, SystemExit):
        return f"作例 0 件のタグです（名前が違います）: {tag}。別名は確かめられませんでした（{aliases}）"
    if aliases:
        return f"改名されています。{tag} → {aliases[0].get('consequent_name')} に直してください"
    groups = tag_candidates(tag, sleep)
    found = "。".join(groups) if groups else "似た名前も見つかりません"
    return f"作例 0 件で別名もありません。名前が違います: {tag}。{found}"


def api_alive(tag: str, sleep: float) -> str:
    """related_tag が落ちたとき、API 全体が死んでいるのか切り分ける。

    related_tag は重い集計なので、混雑時にここだけ止まることがある。
    2026-11-04 の 21:40 から 7 時間以上 503 が続いたが、手元から Danbooru は
    引けない（DNS で止まる）ので、サイト全体なのかこの経路だけなのかを
    確かめられなかった。落ちたときだけ軽い tags.json を 1 回引いて、
    どちらなのかを理由に書く。
    """
    time.sleep(sleep)
    url = "https://danbooru.donmai.us/tags.json?" + urllib.parse.urlencode(
        {"search[name]": tag, "limit": 1}
    )
    try:
        rows = json.loads(http(url))
    except SystemExit as err:
        head = str(err).splitlines()[0]
        return f"tags.json も落ちています（{head}）。API 全体が落ちている"
    found = f"作例 {(rows[0].get('post_count') or 0)} 件" if rows else "タグ行なし"
    return f"tags.json は応答します（{found}）。related_tag だけが落ちている"


def cmd_danbooru(args) -> int:
    tag = args.tag.strip()
    # キャラクタータグと同時に付く一般タグの頻度 = そのキャラの外見の群衆合意。
    # solo（一人絵）に限定しないと、同じ絵に写る別キャラの髪色などが混入する。
    query = tag if args.no_solo else f"{tag} solo"
    url = (
        "https://danbooru.donmai.us/related_tag.json?"
        + urllib.parse.urlencode({"query": query, "category": "General", "limit": args.limit})
    )
    try:
        raw = json.loads(http(url))
    except SystemExit as err:
        head = str(err).splitlines()[0]
        # 429 のときは切り分けを撃たない。原因は「速すぎる」と分かっている
        # のに、失敗ごとに追加の問い合わせを出すと制限をさらに悪くする。
        # 実際 2026-11-14 は 8 件の失敗それぞれに tags.json を 1 回ずつ
        # 足していて、自分で傷を広げていた。
        if "HTTP 429" in head:
            raise SystemExit(head)
        # auto.py の reason_of は stderr の 1 行目しか要約に残さない。
        # 切り分けを改行で足すと last_run.yaml から落ちるので同じ行に置く。
        raise SystemExit(f"{head}／切り分け: {api_alive(tag, args.sleep)}")
    related = []
    for row in raw.get("related_tags", []):
        info = row.get("tag") or {}
        related.append(
            {
                "name": info.get("name"),
                "post_count": info.get("post_count"),
                "frequency": round(float(row.get("frequency") or 0.0), 4),
            }
        )
    if not related:
        raise SystemExit(no_related_reason(tag, args.sleep))

    time.sleep(args.sleep)
    wiki_url = f"https://danbooru.donmai.us/wiki_pages/{urllib.parse.quote(tag)}.json"
    wiki = {}
    try:
        wiki_raw = json.loads(http(wiki_url))
        wiki = {"other_names": wiki_raw.get("other_names", []), "body": wiki_raw.get("body", "")[:2000]}
    except SystemExit:
        pass  # wiki が無いタグもある

    # related_tags 以外の top-level をそのまま控える。75巡目に、人物の作例数を
    # related_tags から取ろうとして 1girl の件数を拾う失敗をした。応答のどこに
    # 何があるのかを想像で決めたせい。次からは実物を見て決められるようにする。
    raw_meta = {k: v for k, v in raw.items() if k != "related_tags"}
    out = {
        "source": "danbooru",
        "tag": tag,
        "raw_meta": raw_meta,
        "url": f"https://danbooru.donmai.us/posts?tags={urllib.parse.quote(tag)}",
        "fetched_at": time.strftime("%Y-%m-%d"),
        "wiki": wiki,
        "related_tags": related,
    }
    slug = common.slugify(tag)
    out_path = Path(args.out) if args.out else SOURCES / f"danbooru_{slug}.json"
    save(out_path, json.dumps(out, ensure_ascii=False, indent=2))
    top = ", ".join(f"{r['name']} {r['frequency']:.0%}" for r in related[:8])
    print(f"  上位: {top}")
    # 応答の top-level をログに出す。work/ はコミットされないので、保存しただけでは
    # 手元から中身が見られない。人物の作例数がここにあるのかを実物で確かめるため、
    # 1 行だけ出す（76巡目。想像した形で作った母数が 1girl の件数だった反省）。
    print(f"  応答の top-level: {json.dumps(raw_meta, ensure_ascii=False)[:300]}")
    print("  → merge.py に --danbooru で渡すと外見の見出し語に翻訳される")
    return 0


TAG_STRIP_RE = re.compile(r"<(script|style|nav|header|footer)[^>]*>.*?</\1>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")


def iri_to_uri(url: str) -> str:
    """日本語などの非 ASCII を含む URL をパーセントエンコードする。"""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(
        (
            parts.scheme,
            parts.netloc.encode("idna").decode("ascii") if parts.netloc else parts.netloc,
            urllib.parse.quote(parts.path, safe="/%"),
            urllib.parse.quote(parts.query, safe="=&%"),
            urllib.parse.quote(parts.fragment, safe="%"),
        )
    )


def cmd_who(args) -> int:
    """ある一般タグから、その特徴を持つ人物タグを引く（逆引き）。

    これまでキューの補充は人物名を思い付く方式でやっていたが、813 名・
    320 作品まで来て枯れた（2026-11-12 の補充は候補 56 名のうち 43 名が
    既収録）。薄い軸を埋めたいのに、その軸に作例の多い人物が居るかどうかは
    Danbooru を引かないと分からず、綴りも当てに行くしかなかった。

    related_tag は category=Character も返す。巫女なら miko、ナースなら
    nurse を渡せば、その特徴と一緒に付くことの多い人物タグが並ぶ。
    名前は Danbooru 自身が返すので綴りを当てる必要もなくなる。
    """
    for tag in args.tags:
        time.sleep(args.sleep)
        url = (
            "https://danbooru.donmai.us/related_tag.json?"
            + urllib.parse.urlencode(
                {"query": tag, "category": "Character", "limit": args.limit}
            )
        )
        print(f"\n■ {tag}")
        try:
            raw = json.loads(http(url))
        except SystemExit as err:
            print(f"  引けません: {str(err).splitlines()[0]}")
            continue
        rows = []
        for row in raw.get("related_tags", []):
            info = row.get("tag") or {}
            if info.get("name"):
                rows.append(
                    (info["name"], info.get("post_count") or 0,
                     round(float(row.get("frequency") or 0.0), 3))
                )
        if not rows:
            print("  該当する人物タグがありません")
            continue
        for name, count, freq in rows:
            print(f"  {name:48s} 作例 {count:7d}  共起 {freq:.3f}")
    return 0


def cmd_works(args) -> int:
    """ある一般タグから、その特徴を持つ作品タグを引く（作品の逆引き）。

    138巡目に足した。キューの補充は 2 段構えで、まず作品を決め、次にその
    作品の人物タグを who で引いて母数を測る。1 段目をこちらの記憶でやって
    きたが、収録 1,899 名・538 作品まで来て枯れた（137巡目は候補 22 件の
    うち 2 件が二重登録で、その前の巡は候補の 6 割が既にキューにあった）。

    related_tag は category=Copyright も返す。1 段目も Danbooru に出させる。
    返った作品タグを収録済みの作品と突き合わせれば、まだ掘っていない作品が
    作例の多い順に並ぶ。136巡目に試した「一般タグから人物を引く」方式は
    もう多い作品の人物を連れてきたが、作品の側を引いて収録と差し引けば、
    同じ偏りを逆手に取って「多いのにまだ無い作品」が出る。
    """
    for tag in args.tags:
        time.sleep(args.sleep)
        url = (
            "https://danbooru.donmai.us/related_tag.json?"
            + urllib.parse.urlencode(
                {"query": tag, "category": "Copyright", "limit": args.limit}
            )
        )
        print(f"\n■ {tag}")
        try:
            raw = json.loads(http(url))
        except SystemExit as err:
            print(f"  引けません: {str(err).splitlines()[0]}")
            continue
        rows = []
        for row in raw.get("related_tags", []):
            info = row.get("tag") or {}
            if info.get("name"):
                rows.append(
                    (info["name"], info.get("post_count") or 0,
                     round(float(row.get("frequency") or 0.0), 3))
                )
        if not rows:
            print("  該当する作品タグがありません")
            continue
        for name, count, freq in rows:
            print(f"  {name:48s} 作例 {count:8d}  共起 {freq:.3f}")
    return 0


def cmd_solo(args) -> int:
    """人物タグの solo 作例数（＝取り込み後の母数）を先に数える。

    96 巡目に足した。who が出す「作例」は post_count、つまりそのタグの
    投稿数すべてである。ところが取り込みが使うのは solo に絞った数で、
    記録に残る母数も頻度の分母もそちらになる。両者の比は人物ごとにまるで
    違っていて、53期目の 11 名では 13%〜51% に散っていた（ナポレオン
    2,386→1,229、グズマ 1,141→145）。そのため who の総数に下限を引いても
    母数は動かない（200 枚→1,000 枚に上げて中央値 555→583 枚）。

    ここは related_tag を limit=1 で引き、応答の top-level post_count だけを
    見る。merge.py が母数として読むのと同じ値なので、選ぶ前に本当の母数が
    分かる。1 件 1 リクエストなので、who の出力から名前を絞ってから渡す。
    """
    for tag in args.tags:
        time.sleep(args.sleep)
        url = (
            "https://danbooru.donmai.us/related_tag.json?"
            + urllib.parse.urlencode(
                {"query": f"{tag} solo", "category": "Character", "limit": 1}
            )
        )
        try:
            raw = json.loads(http(url))
        except SystemExit as err:
            print(f"  {tag:48s} 引けません: {str(err).splitlines()[0]}")
            continue
        count = raw.get("post_count")
        if not isinstance(count, int):
            print(f"  {tag:48s} 母数が取れません（応答に post_count が無い）")
            continue
        print(f"  {tag:48s} 母数 {count:7d}")
    return 0


def cmd_page(args) -> int:
    raw = http(iri_to_uri(args.url)).decode("utf-8", "replace")
    text = TAG_STRIP_RE.sub(" ", raw)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", text, flags=re.I)
    text = TAG_RE.sub(" ", text)
    text = html_mod.unescape(text)
    lines = [re.sub(r"[ \t　]+", " ", line).strip() for line in text.splitlines()]
    body = "\n".join(line for line in lines if line)

    slug = common.slugify(urllib.parse.urlparse(args.url).path) or "page"
    out_path = Path(args.out) if args.out else SOURCES / f"page_{slug}.txt"
    header = f"# source: {args.url}\n# fetched: {time.strftime('%Y-%m-%d')}\n\n"
    save(out_path, header + body)
    print(f"  {len(body)} 文字。facts.py --pages に渡して事実を抽出する")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sleep", type=float, default=1.0, help="連続リクエストの間隔（秒）")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("anilist", help="AniList でキャラクターを検索する")
    p.add_argument("search", help="キャラクター名（ローマ字が確実）")
    p.add_argument("--download-image", action="store_true", help="公式画像も保存する（tagger.py 用）")
    p.add_argument("--out", help="保存先を指定する")
    p.set_defaults(func=cmd_anilist)

    p = sub.add_parser("danbooru", help="Danbooru の関連タグ集計（外見の群衆合意）")
    p.add_argument("tag", help="キャラクタータグ（例: anya_(spy_x_family)）")
    p.add_argument("--limit", type=int, default=80)
    p.add_argument("--no-solo", action="store_true", help="solo（一人絵）への限定を外す")
    p.add_argument("--out", help="保存先を指定する")
    p.set_defaults(func=cmd_danbooru)

    p = sub.add_parser("who", help="一般タグから、その特徴を持つ人物タグを逆引きする")
    p.add_argument("tags", nargs="+", help="一般タグ（例: miko nurse butler freckles）")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(func=cmd_who)

    p = sub.add_parser("works", help="一般タグから、その特徴を持つ作品タグを逆引きする")
    p.add_argument("tags", nargs="+", help="一般タグ（例: school_uniform sword magic）")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_works)

    p = sub.add_parser("solo", help="人物タグの solo 作例数（母数）を数える")
    p.add_argument("tags", nargs="+", help="人物タグ（例: guzma_(pokemon) napoleon_bonaparte_(fate)）")
    p.set_defaults(func=cmd_solo)

    p = sub.add_parser("page", help="任意の 1 ページを取得してテキスト化する")
    p.add_argument("url")
    p.add_argument("--out", help="保存先を指定する")
    p.set_defaults(func=cmd_page)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
