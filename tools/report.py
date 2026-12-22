#!/usr/bin/env python3
"""語彙の穴の定期レビュー用レポート。

毎巡「実例0の語はどれか」「どの軸が薄いか」「閾値に届かなかったタグは何か」を
その場限りのワンライナーで数えていたので、同じ数え方を毎回できるようにまとめた。

  python3 tools/report.py            … 全部
  python3 tools/report.py gaps       … 実例0の見出し語だけ
  python3 tools/report.py near       … 閾値に届かなかったタグの実測値だけ
  python3 tools/report.py names      … 名前の読みと Danbooru タグの食い違い
  python3 tools/report.py identity   … 共有率の高い語ばかりの人物を洗い出す
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "docs" / "data" / "db.json"
SUGGESTIONS = ROOT / "data" / "suggestions.yaml"


def load_db() -> dict:
    if not DB.exists():
        raise SystemExit("docs/data/db.json がありません。先に python3 tools/build.py を実行してください。")
    return json.loads(DB.read_text(encoding="utf-8"))


def load_suggestions() -> list[dict]:
    if not SUGGESTIONS.exists():
        return []
    try:
        return yaml.safe_load(SUGGESTIONS.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as err:
        print(f"警告: {SUGGESTIONS} を読めません（{err.__class__.__name__}）")
        return []


def axis_names(db: dict) -> dict[str, str]:
    return {
        axis["id"]: f"{group['name']}/{axis['name']}"
        for group in db["groups"]
        for axis in group["axes"]
    }


def report_gaps(db: dict) -> None:
    """実例が付いていない見出し語。次にどのキャラを入れるかの根拠になる。"""
    names = axis_names(db)
    empty: dict[str, list[str]] = defaultdict(list)
    thin: dict[str, list[str]] = defaultdict(list)
    for element in db["elements"]:
        count = len(element.get("characters") or [])
        if count == 0:
            empty[element["axis"]].append(element["name"])
        elif count == 1:
            thin[element["axis"]].append(element["name"])

    total = len(db["elements"])
    filled = total - sum(len(v) for v in empty.values())
    print(f"■ 実例のある見出し語: {filled} / {total}")
    if empty:
        print(f"\n  実例0（{sum(len(v) for v in empty.values())} 語）")
        for axis in sorted(empty):
            print(f"    {names.get(axis, axis)}: {'・'.join(sorted(empty[axis]))}")
    if thin:
        print(f"\n  実例1件だけ（{sum(len(v) for v in thin.values())} 語）")
        for axis in sorted(thin):
            print(f"    {names.get(axis, axis)}: {'・'.join(sorted(thin[axis]))}")


def report_axes(db: dict) -> None:
    """軸ごとの語数と実例の付き方。語を足すべき軸を見つける。"""
    names = axis_names(db)
    print("\n■ 軸ごとの状況（語数 / 実例のある語 / 延べ採用数）")
    per_axis: dict[str, list[dict]] = defaultdict(list)
    for element in db["elements"]:
        per_axis[element["axis"]].append(element)
    for axis in sorted(per_axis, key=lambda a: (names.get(a, a))):
        items = per_axis[axis]
        used = sum(1 for e in items if e.get("characters"))
        hits = sum(len(e.get("characters") or []) for e in items)
        flag = "  ←薄い" if used < len(items) / 2 else ""
        print(f"  {names.get(axis, axis):<18} {len(items):>3} 語 / {used:>3} 語に実例 / 延べ {hits:>4}{flag}")


def report_near_miss(suggestions: list[dict]) -> None:
    """閾値に届かなかったタグの実測値。閾値を勘で下げないための材料。"""
    print("\n■ 閾値に届かなかった対応（near_miss）")
    best: dict[tuple[str, str], dict] = {}
    counts: Counter = Counter()
    for entry in suggestions:
        for miss in entry.get("near_miss") or []:
            key = (miss["id"], miss.get("tag") or "")
            counts[key] += 1
            if key not in best or miss["frequency"] > best[key]["frequency"]:
                best[key] = {**miss, "name": entry.get("name", entry["id"])}
    if not best:
        print("  記録なし（取り込みを一度も実行していないか、全て閾値を超えている）")
        return
    print("  見出し語        タグ                       最高値 閾値  件数  最高値のキャラ")
    for key, miss in sorted(best.items(), key=lambda kv: -kv[1]["frequency"]):
        print(
            f"  {key[0]:<14} {key[1]:<26} {miss['frequency']:.2f}  {miss['threshold']:.2f}"
            f"  {counts[key]:>3}   {miss['name']}"
        )
    print("  ※ 最高値が閾値のすぐ下で件数が多いものは、閾値を下げる根拠になる。")
    print("     逆に単発で低いものは、そのキャラの絵柄の揺れなので触らない。")


def works_by_id() -> dict[str, str]:
    """人物 id → 作品名。未対応タグが何作品から出ているかを数えるのに使う。"""
    payload = yaml.safe_load((ROOT / "data" / "queue.yaml").read_text(encoding="utf-8")) or {}
    entries = payload.get("characters") if isinstance(payload, dict) else payload
    return {e["id"]: e.get("work") or "?" for e in entries or []}


def elements_by_id() -> dict[str, list[str]]:
    """人物 id → 既に付いている要素 id。未対応タグを見るときに必ず要る。"""
    path = ROOT / "data" / "characters_auto.yaml"
    if not path.exists():
        return {}
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return {e["id"]: [x["id"] for x in e.get("elements") or []] for e in entries}


def report_queue(db: dict) -> None:
    """キューの重複を、タグの綴り違いまで含めて洗い出す。

    125〜127巡目に 6 回、同じ人物を二度キューへ書いた。Danbooru は同じ人物に
    別綴りのタグを持つことがあり（thorfinn と thorfinn_thorsson、
    shion_(tensura) と shion_(tensei_shitara_slime_datta_ken)、
    kougami_shinya と kougami_shin'ya）、タグをそのまま突き合わせても
    気付けない。build.py は名前＋作品で弾いてくれるが、弾かれる前に
    母数を測る手間が無駄になる。括弧とアポストロフィと下線を落として
    比べると、その型のうち括弧違い・記号違いは先に見つかる。

    名前が違う形（ヴァイオレット・エヴァーガーデンのように既収録の記録が
    別タグを持つ）はここでは見つからないので、下の db との照合で見る。
    """
    queue_path = ROOT / "data" / "queue.yaml"
    if not queue_path.exists():
        return
    entries = (yaml.safe_load(queue_path.read_text(encoding="utf-8")) or {}).get("characters") or []

    def loose_tag(tag: str) -> str:
        tag = re.sub(r"\([^)]*\)", "", tag or "")
        tag = re.sub(r"[^a-z0-9]", "", tag.lower())
        # 128巡目。katsuki_yuuri と katsuki_yuri で 7 例目を踏んだ。Danbooru の
        # ローマ字は長音の綴りが揺れる（yuuri／yuri、shuuko／shuko、
        # kyou／kyo）ので、重なった母音と ou を潰してから比べる。
        tag = re.sub(r"ou", "o", tag)
        return re.sub(r"([aeiou])\1+", r"\1", tag)

    # 括弧を落とすだけだと、別作品の同名（吹雪が 3 人、トキが 2 人）が
    # まとめて出る。括弧の中身こそが別人の印なので、作品が同じものだけを見る。
    by_tag: dict[tuple[str, str], list[str]] = {}
    for entry in entries:
        tag = entry.get("danbooru")
        if not tag:
            continue
        key = (loose_tag(tag), entry.get("work") or "")
        by_tag.setdefault(key, []).append(f"{entry.get('name')}（{entry.get('danbooru')}）")
    dup = {k: v for k, v in by_tag.items() if len(v) > 1}
    # 128巡目に「片方がもう片方の頭に入っている綴り」（thorfinn と
    # thorfinn_thorsson）も拾おうとしたが、やめた。同じ作品でも
    # ジャンヌ・ダルクとジャンヌ・ダルク〔オルタ〕、空崎ヒナとヒナタのように
    # 頭が同じな別人がいて、本物 1 件に対して偽陽性が 2 件出る。
    # 頭一致は人物の同一性を意味しない。
    print(f"\n■ キューの中で同じ作品の同じ人物を二度書いている件: {len(dup)}")
    for who in dup.values():
        print("    " + " ／ ".join(who))

    names = {(c["name"], c.get("work")) for c in db["characters"]}
    ids = {c["id"] for c in db["characters"]}
    clash = [e for e in entries if e["id"] not in ids and (e.get("name"), e.get("work")) in names]
    print(f"  既収録と名前＋作品が同じなのに id が違う件: {len(clash)}")
    for entry in clash:
        print(f"    {entry.get('name')}（{entry.get('work')}） id={entry['id']}")

    todo = [e for e in entries if e["id"] not in ids and not e.get("skip")]
    print(f"  未処理: {len(todo)} 件（skip を除く）")


def report_orphans() -> None:
    """キューに無い自動記録。当て直しが永久に来ない記録を洗い出す。

    73 巡目に見つけた。綴りが解決できなかった人物をキューから外したとき、
    characters_auto.yaml の記録はそのまま残る。auto.py はキューを見て
    処理対象を決めるので、キューに無い id は二度と当て直されない。
    見出し語を足しても閾値を変えても、その記録だけ取り残される。
    黙って残るのが問題なので、毎回の確認で見えるようにする。
    """
    queue_path = ROOT / "data" / "queue.yaml"
    auto_path = ROOT / "data" / "characters_auto.yaml"
    if not queue_path.exists() or not auto_path.exists():
        return
    payload = yaml.safe_load(queue_path.read_text(encoding="utf-8")) or {}
    entries = payload.get("characters") if isinstance(payload, dict) else payload
    queued = {e["id"] for e in entries or [] if e.get("id")}
    auto = yaml.safe_load(auto_path.read_text(encoding="utf-8")) or []
    orphans = [c for c in auto if c.get("id") not in queued]
    print(f"\n■ キューに無い自動記録（当て直しが来ない）: {len(orphans)} 件")
    for c in orphans:
        n = len(c.get("elements") or [])
        print(f"  {c.get('name')}（{c.get('work')}）{n} 要素  id={c.get('id')}")
    if not orphans:
        print("  なし")


def report_balance(db: dict) -> None:
    """収録の偏りを数える。作品・年代・作画タグの 3 つ。

    日次の手順は「作品・年代・性別が偏らないように」と言っているのに、
    性別だけ数える手が無かった。90巡目に、Danbooru の 1girl / 1boy の
    割合を記録へ残すようにした（analysis.作画）。これは「その人物がどう
    描かれているか」のタグで、人物の属性をこちらで決めるものではない。
    偏りを数えるためだけに置いてある。全件を取り直すまで埋まらない。
    """
    chars = db["characters"]
    print(f"\n■ 収録の偏り（{len(chars)} 名）")

    # 1950 年より前は手で書いた古典（竹取物語 900 年・ホームズ 1887 年など）で、
    # 年は正しく刊行年。10 年刻みにすると 1 件ずつ並んで読めないので束ねる。
    decades: Counter = Counter()
    for c in chars:
        year = c.get("year")
        if not isinstance(year, int):
            decades[0] += 1
        elif year < 1950:
            decades[1] += 1
        else:
            decades[year // 10 * 10] += 1
    print("  年代:")
    for dec in sorted(decades):
        label = {0: "年不明", 1: "1950年以前"}.get(dec, f"{dec}年代")
        n = decades[dec]
        print(f"    {label:>10}  {n:4d} 名 ({n / len(chars) * 100:4.1f}%)")

    works = Counter(c.get("work") for c in chars)
    print(f"  作品: {len(works)} 作品。上位 5 件は")
    for work, n in works.most_common(5):
        print(f"    {n:3d} 名  {work}")

    figure: Counter = Counter()
    for c in chars:
        tag = ((c.get("analysis") or {}).get("作画") or "").split(" ")[0]
        figure[tag or "（未取得）"] += 1
    print("  作画タグ（Danbooru の 1girl / 1boy。偏りを数えるためだけの指標）:")
    for tag, n in figure.most_common():
        print(f"    {tag:>10}  {n:4d} 名 ({n / len(chars) * 100:4.1f}%)")


def report_thresholds(suggestions: list[dict]) -> None:
    """既定より高く設定した閾値が、何を弾いているかを見る。

    89巡目に、66巡目から使ってきた規則（0.30〜閾値の帯に 2 名以上居るときだけ
    下げる）が機能しなくなっているのに気付いた。収録が 1126 名まで増えた今、
    286 語のうち 68 語がその条件を満たす。黒髪 18 名・長髪 29 名・青い目 24 名
    のような基本の語まで並ぶ。11巡目に測った通り「閾値に届かなかった側は
    0.30〜0.35 に密集していて境界に谷が無い」ので、母数が増えれば全ての語が
    条件を満たしてしまう。286 語の 4 分の 1 で発火する条件は規則ではない。

    82巡目にゴーグルを 0.30 へ下げたとき、この規則を根拠にした。実測は
    ウソップ 0.3455・銀狼 0.3064 で、どちらも既定 0.35 のすぐ下、つまり
    ただの裾だった。付いた 2 名は目で見て正しかったので戻さないが、
    判断の根拠としては弱かった。

    代わりに出すのはこれ。既定より高く設定した閾値について、既定（0.35）と
    その閾値の間に居る実測を数える。高く設定したのは「そのタグは該当率が
    高いから」という意図なので、間に人が居るのは想定通りでもある。だから
    これは規則ではなく診断で、下げるかどうかは人が決める。
    """
    import yaml as _yaml

    wd = _yaml.safe_load((ROOT / "tools" / "ingest" / "wd_map.yaml").read_text(encoding="utf-8"))
    default = (wd.get("defaults") or {}).get("threshold", 0.35)
    names = {}
    for path in sorted((ROOT / "data" / "elements").glob("*.yaml")):
        for item in _yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            names[item["id"]] = item.get("name")

    seen: dict[str, list[tuple[float, str, float]]] = {}
    for entry in suggestions:
        for miss in entry.get("near_miss") or []:
            seen.setdefault(miss["id"], []).append(
                (miss["frequency"], entry.get("name"), miss["threshold"])
            )

    rows = []
    for wid, values in seen.items():
        threshold = values[0][2]
        if threshold <= default:
            continue
        above = sorted((v for v in values if v[0] > default), reverse=True)
        if len(above) >= 2:
            rows.append((len(above), threshold, wid, above[:4]))
    rows.sort(key=lambda x: -x[0])

    print(f"\n■ 既定（{default}）より高い閾値が弾いている実測: {len(rows)} 語")
    print("  高くしたのは意図なので、居ること自体は異常ではない。下げるかは人が決める。")
    for count, threshold, wid, top in rows:
        head = "・".join(f"{name} {freq:.3f}" for freq, name, _ in top)
        print(f"  {names.get(wid, wid)}（閾値 {threshold}）… {count} 名が間に居る: {head}")
    if not rows:
        print("  なし")


def report_thin_sample(db: dict) -> None:
    """母数が小さすぎて閾値が意味を失っている記録を洗い出す。

    87巡目に見つけた。Danbooru の頻度は「その人物のタグが付いた solo 投稿の
    うち、このタグも付いている割合」なので、母数が 1 枚ならその 1 枚に写って
    いるタグは全部 100% になり、どんな閾値も越える。群衆合意を見ているつもりで、
    1 人の絵描きの 1 枚を見ていることになる。

    実測（1111 名）。母数ごとの 1人あたり要素数は、
      1-2枚 … 5.80（danbooru 由来 5.33）
      3-5枚 … 3.94
      6-10枚 … 4.46
      11-20枚 … 4.19
      21-50枚 … 4.24
      101枚以上 … 6.07（danbooru 由来 5.02）
    1-2 枚の帯が 101 枚以上の帯と並ぶのは、証拠が多いからではなく閾値が
    効いていないから。ルフレは 1 枚から 8 要素、上杉達也と星野鉄郎は 2 枚から
    7 要素を取っている。

    merge.py に下限を入れるかどうかは、公開済みの記録から要素を落とす判断に
    なるので人に諮る。ここでは見えるようにするだけ。
    """
    rows = []
    for c in db["characters"]:
        n = (c.get("analysis") or {}).get("作例")
        if not isinstance(n, int) or n > 10:
            continue
        dan = [e for e in (c.get("elements") or []) if e.get("src") == "danbooru"]
        if dan:
            rows.append((n, len(dan), c))
    rows.sort(key=lambda x: (x[0], -x[1]))
    # confidence: low は原因が 2 つある。ここで内訳も出して、取り違えないようにする。
    thin_low = freq_low = 0
    for c in db["characters"]:
        for e in c.get("elements") or []:
            if e.get("confidence") != "low":
                continue
            if "枚のみ" in (e.get("note") or ""):
                thin_low += 1
            else:
                freq_low += 1
    print(f"\n■ 母数が 10 枚以下なのに danbooru 由来の要素を持つ記録: {len(rows)} 件")
    print(f"  confidence: low の内訳 … 作例が少ない {thin_low} 語 ／ "
          f"頻度が 0.45 未満 {freq_low} 語（原因が 2 つあるので note で区別する）")
    print("  母数 1 枚ならその絵のタグは全部 100% になり、閾値が効かない。")
    print("  群衆合意ではなく 1 枚の絵を見ていることになる。")
    for n, dn, c in rows[:30]:
        print(f"  {n:3d}枚 {dn:2d}語  {c.get('name')}（{c.get('work')}）")
    if not rows:
        print("  なし")


def report_images(db: dict) -> None:
    """肖像が別作品の同名キャラのものになっていないか見る。

    80巡目に見つけた。fetch.py の AniList 検索は Character(search:) で
    最上位 1 件を無条件に採る。検索名が 1 語の人物が 1044 名のうち 257 名
    居るので、「ヒナタ」や「カンナ」のような名前では別作品の同名キャラが
    返り、その肖像が静かに入れ替わる。記録には URL しか残っていなかったので
    気付く手がかりが無かった。merge.py が image.media にその人物の出演作品を
    残すようにしたので、ここで作品名と突き合わせる。

    合わないからといって間違いとは限らない。AniList はゲーム単体を持たない
    ことが多く（東方Project・原神・ブルーアーカイブなど）、アニメ化された
    題だけが載る。なので「作品名が出演作に無い」は人が見る手掛かりとして
    出すだけで、ビルドは落とさない。media が空の記録は判定材料が無いので
    別に数える。
    """
    # 作品名と AniList の題が違う綴りで同じものを指す場合の対応表（81巡目）。
    # 996 件に当てたら 149 件挙がり、そのうち 77 件がこの型の空振りだった。
    # 放っておくと毎回同じ 72 件が並んで、本物の取り違えが埋もれる。
    # 鍵は data/queue.yaml の work、値は AniList の題に出る断片。
    # 断片は「その作品のものだと言い切れる」ものだけにする。広く取ると
    # 本物の取り違えを隠す。
    ALIASES = {
        # 134巡目。蒼崎橙子（肖像は正しい）が引っ掛かった。AniList の出演作が
        # 空の境界 と Fate/stay night で、こちらの作品名は 魔法使いの夜。
        # 型月の作品は人物を共有する（蒼崎姉妹・両儀式）ので、別題を並べる。
        "魔法使いの夜": ["空の境界", "fate/stay night", "kara no kyoukai"],
        # 130巡目。佐天涙子（肖像は正しい）が引っ掛かった。AniList の出演作が
        # とある科学の超電磁砲 で、こちらの作品名は とある魔術の禁書目録。
        # 同じシリーズの別題で、食蜂操祈も同じ形。シリーズを 1 作品として
        # まとめている以上、別題を並べるしかない。
        "とある魔術の禁書目録": [
            "とある科学の超電磁砲", "とある科学の一方通行", "とある暗部の",
            "toaru kagaku", "toaru anbu",
        ],
        "東方Project": ["東方", "秘封倶楽部", "grimoireofusami"],
        "崩壊：スターレイル": ["崩坏"],
        "崩壊:スターレイル": ["崩坏"],
        "崩壊3rd": ["崩坏", "戦乙女", "黄金庭院"],
        "ゼンレスゾーンゼロ": ["绝区零"],
        "魔道祖師": ["魔道祖师"],
        # 112巡目。陸光・程小時（どちらも肖像は正しい）が引っ掛かった。
        # AniList 側の題が簡体字の 时光代理人 で、こちらは 時光代理人。
        # NFKC は簡体字と繁体字・日本の漢字を揃えないので別物と判定される。
        # 崩坏・魔道祖师 と同じ型で、中国作品を入れるたびに出る。
        "時光代理人": ["时光代理人", "linkclick"],
        "VOCALOID": ["プロジェクトセカイ", "絶望先生"],
        "UTAU": ["初音みっくす"],
        "にじさんじ": ["バーチャルさんはみている", "ちょこさんじ"],
        "リーグ・オブ・レジェンド": ["anewjourney", "英雄联盟", "乘风归", "光与蚀"],
        "ペルソナ3": ["persona"],
        "ペルソナ5": ["persona"],
        "スーパーダンガンロンパ2": ["ダンガンロンパ", "danganronpa"],
        "ドラゴンボール ファイターズ": ["ドラゴンボール"],
        "Dr.スランプ": ["ドラゴンボール"],
        "ファイナルファンタジーX": ["キングダムハーツ", "kingdomhearts"],
        "ファイナルファンタジーVIII": ["キングダムハーツ", "kingdomhearts"],
        "アークナイツ": ["明日方舟", "arknights", "テラライブ", "暮岁闲谈"],
        "ファイアーエムブレム風花雪月": ["ファイアーエムブレム", "fireemblem"],
        "頭文字D": ["頭文字"],
        "ポケットモンスター スカーレット・バイオレット": ["ポケットモンスター"],
        "ポケットモンスター": ["POKÉTOON", "ポケモン"],
        "賭博黙示録カイジ": ["カイジ"],
        "サムライスピリッツ": ["samuraispirits"],
        "世話やき狐の仙狐さん": ["世話やきキツネ"],
        "メタルギアソリッド": ["metalgearsolid"],
        "すーぱーそに子": ["そにアニ", "supersonico"],
        "キューティーハニー": ["キューティーハニー", "cutiehoney"],
        "宇宙戦艦ヤマト": ["宇宙戦艦ヤマト"],
        "巨人の星": ["巨人の星", "新・巨人の星"],
        # 93巡目。ゲーム本体が AniList に無く、派生のアニメだけがある型。
        # ナルメアがこれで引っ掛かったが、肖像は本人だった（誤検出）。
        "グランブルーファンタジー": ["granbluefantasy", "ぐらぶるっ", "guraburu"],
        # 94巡目。93巡目に 5 件を先回りで足したが、別名を外して走らせたところ
        # 効いていたのは剣盾の 1 件だけだった（AniList 側が「ポケットモンスター
        # (2019)」「薄明の翼」で、作品名と文字が重ならない）。残り 4 件
        # （ファイナルファンタジーVII・ペルソナ4・サン・ムーン・ウマ娘）は
        # 題が元から重なっていて空振りだったので消した。先回りはしない方がよい。
        "ポケットモンスター ソード・シールド": ["ポケットモンスター", "ポケモン", "pokemon"],
        # 107巡目。クレイジー・オリーの肖像（正しい）が引っ掛かった。
        # ホロライブの面々は AniList 側の出演作が ホロのぐらふぃてぃ や
        # ゾンちゅう で、「ホロライブ」の字を含まないことがある。
        # 雪花ラミィは『ホロライブ・オルタナティブ』が入っていて通っていた。
        "ホロライブ": ["ホロのぐらふぃてぃ", "holonograffiti", "hololive", "ゾンちゅう"],
    }

    rows = [c for c in db["characters"] if (c.get("image") or {}).get("url")]
    no_media = [c for c in rows if not (c.get("image") or {}).get("media")]
    suspect = []
    for c in rows:
        media = (c.get("image") or {}).get("media") or ""
        if not media:
            continue
        work_raw = c.get("work") or ""
        work = loose(work_raw)
        titles = [loose(t) for t in media.split(" / ")]
        keys = [work] + [loose(a) for a in ALIASES.get(work_raw, [])]
        hit = any(k and any(k in t or t in k for t in titles if t) for k in keys)
        if work and not hit:
            suspect.append((c, media))
    print(f"\n■ 肖像の出典が作品と噛み合わない件: {len(suspect)} 件")
    print(f"  判定材料が無い（出演作が取れていない）記録: {len(no_media)} 件")
    print("  AniList がゲーム単体を持たない場合もあるので、別人かどうかは人が見る。")
    for c, media in suspect[:40]:
        print(f"  {c.get('name')}（{c.get('work')}）")
        print(f"      AniList の出演作: {media[:110]}")
    if not suspect:
        print("  なし")


def report_unmapped(suggestions: list[dict]) -> None:
    """対応表に無い高頻度タグと、資料レーンからの新語提案。

    昇格の基準は「2 作品以上から独立に出ていること」なので、件数ではなく
    作品数で数える。件数で数えていたせいで、鉄拳の 2 人から出た
    v-shaped_eyebrows が「複数作品」と出て、1 作品しか裏が無いのに
    基準を満たしたように見えていた（8 種のうち実際に 2 作品だったのは 4 種）。

    タグごとに、報告した人物と、その人物が既に持っている要素も出す。
    61巡目に white_wings・body_fur・single_side_bun・blue_cape の 4 綴りを
    「対応表の穴」として足したが、当て直しても実例が 1 件も増えなかった。
    報告していた 10 名全員が、もっと広いタグで既に同じ見出し語を持って
    いた（天使の悪魔は wings 92%、しずえは furry 89%、ミカは hair_bun 70%、
    力石徹は cape 100%）。色や部位の下位タグはたいてい上位タグの傘の下に
    あるので、穴ではなく重複でしかない。足す前に確かめられるようにする。
    """
    works = works_by_id()
    have = elements_by_id()
    tag_works: dict[str, set[str]] = {}
    tag_count: Counter = Counter()
    tag_best: dict[str, float] = {}
    tag_names: dict[str, list[str]] = {}
    tag_have: dict[str, set[str]] = {}
    proposal_works: dict[str, set[str]] = {}
    for entry in suggestions:
        work = works.get(entry["id"], "?")
        for row in entry.get("unmapped_danbooru") or []:
            tag_works.setdefault(row["tag"], set()).add(work)
            tag_count[row["tag"]] += 1
            tag_best[row["tag"]] = max(tag_best.get(row["tag"], 0.0), row["frequency"])
            tag_names.setdefault(row["tag"], []).append(entry.get("name") or entry["id"])
            tag_have.setdefault(row["tag"], set()).update(have.get(entry["id"]) or [])
        for row in entry.get("new_tag_proposals") or []:
            label = row.get("name") or row.get("tag") or ""
            if label:
                proposal_works.setdefault(label, set()).add(work)

    print(f"\n■ 対応表に無い高頻度タグ（{len(tag_works)} 種）")
    ranked = sorted(tag_works, key=lambda t: (-len(tag_works[t]), -tag_best[t]))
    for tag in ranked[:30]:
        nwork = len(tag_works[tag])
        mark = f"  ←{nwork} 作品" if nwork >= 2 else ""
        print(f"  {tag:<34} {tag_count[tag]:>2} 件 / 最高 {tag_best[tag]:.2f}{mark}")
        if nwork >= 2:
            print(f"      報告した人物: {'・'.join(tag_names[tag][:6])}")
            print(f"      既に持っている要素: {'・'.join(sorted(tag_have[tag])[:14]) or 'なし'}")
    if not tag_works:
        print("  なし")

    print(f"\n■ 資料レーンからの新語提案（{len(proposal_works)} 種）")
    ranked = sorted(proposal_works, key=lambda l: -len(proposal_works[l]))
    for label in ranked[:40]:
        nwork = len(proposal_works[label])
        mark = f"  ←{nwork} 作品" if nwork >= 2 else ""
        print(f"  {label:<28} {nwork:>2} 作品{mark}")
    if not proposal_works:
        print("  なし")


def report_identity(db: dict) -> None:
    """識別力の点検。共有率の高い語ばかりで構成された人物を洗い出す。

    「短髪・黒髪・青い目」だけで出来ている項目は、誰のことも指していない。
    """
    total = len(db["characters"]) or 1
    share = {e["id"]: len(e.get("characters") or []) / total for e in db["elements"]}
    names = {e["id"]: e["name"] for e in db["elements"]}

    print("\n■ 識別力（要素の共有率の低さ。低い語ほどその人を指す）")
    scored = []
    for c in db["characters"]:
        items = c.get("elements") or []
        if not items:
            continue
        # その人物のいちばん珍しい語の共有率。これが高いほど「誰でもない」
        best = min(share.get(i["id"], 0.0) for i in items)
        scored.append((best, c, items))
    scored.sort(key=lambda row: row[0], reverse=True)
    print("  もっとも珍しい語でも共有率が高い＝誰のことも指していない人物:")
    for best, c, items in scored[:10]:
        worst = sorted(items, key=lambda i: share.get(i["id"], 0.0))[:4]
        print(f"    {best:>5.1%}  {c['name']}（{c['work']}）"
              f" … {'・'.join(names.get(i['id'], i['id']) for i in worst)}")

    lanes = Counter()
    for c in db["characters"]:
        for i in c.get("elements") or []:
            lanes[i.get("src") or "（手作業）"] += 1
    print("\n  レーン別の採用数: " + " / ".join(f"{k} {v}" for k, v in lanes.most_common()))


def report_characters(db: dict) -> None:
    """キャラ側の穴。画像・レーン・要素数。"""
    characters = db["characters"]
    no_image = [c for c in characters if not (c.get("image") or {}).get("url")]
    no_gemini = [
        c
        for c in characters
        if "gemini" not in ((c.get("analysis") or {}).get("method") or "")
    ]
    thin = sorted(characters, key=lambda c: len(c.get("elements") or []))[:10]
    print(f"\n■ キャラクター {len(characters)} 名")
    print(f"  画像なし: {len(no_image)} 名" + (f" … {'・'.join(c['name'] for c in no_image[:12])}" if no_image else ""))
    print(f"  資料レーン未通過: {len(no_gemini)} 名" + (f" … {'・'.join(c['name'] for c in no_gemini[:12])}" if no_gemini else ""))
    print("  要素数の少ない順:")
    for c in thin:
        print(f"    {len(c.get('elements') or []):>2} 要素  {c['name']}（{c['work']}）")


def report_run() -> None:
    """直近の取り込みの結果。auto.py が data/last_run.yaml に残したもの。"""
    path = ROOT / "data" / "last_run.yaml"
    if not path.exists():
        print("\n■ 直近の取り込み: まだ記録がありません")
        return
    run = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    print(f"\n■ 直近の取り込み（{run.get('date', '日付不明')}）")
    print(f"  完了 {run.get('完了', '?')} / {run.get('対象', '?')} 件")
    failed = run.get("失敗") or []
    print(f"  失敗 {len(failed)} 件" + (f": {', '.join(failed)}" if failed else ""))
    for name, why in (run.get("失敗の理由") or {}).items():
        print(f"    {name}: {why}")
    for lane, count in (run.get("レーン") or {}).items():
        print(f"  {lane}レーン: {count} 件")
    for lane, why in (run.get("レーンの理由") or {}).items():
        print(f"    {lane}の理由: {why}")
    for kind, count in (run.get("取得元") or {}).items():
        print(f"  {kind}: {count} 件")
    for kind, why in (run.get("取得元の理由") or {}).items():
        print(f"    {kind}の理由: {why}")


def report_ids() -> None:
    """id と Danbooru タグが噛み合っていない件を並べる。

    貼り付けで作っているせいで、id だけ前の行のものが残ることがある。
    それ自体は実害が無いが、名前の側がずれていたことが一度あった
    （橘めいという名前に鮎沢美咲のタグが付いていて、別人の外見を
    取り込んでいた）。検証で落とすには当たりが緩いので、一覧で出す。
    """
    payload = yaml.safe_load((ROOT / "data" / "queue.yaml").read_text(encoding="utf-8")) or {}
    entries = payload.get("characters") if isinstance(payload, dict) else payload
    odd = []
    for entry in entries or []:
        tag = (entry.get("danbooru") or "").split("_(")[0]
        if not tag:
            continue
        shared = set(re.split(r"[-_]", entry["id"])) & set(re.split(r"[-_]", tag))
        if not shared:
            odd.append(f"{entry['id']:24} {entry['name']}（{entry.get('work')}） → {entry['danbooru']}")
    print(f"\n■ id と Danbooru タグに共通の語が無い件: {len(odd)}")
    print("  別名・略称なら問題ない。名前のほうがずれていないかだけ見る。")
    for row in odd:
        print("   ", row)


# かなをローマ字に直すための表。名前の読みと Danbooru タグを照らすのに使う。
# 正確な翻字は目的ではない（それなら辞書が要る）。綴りが大きく違えば
# 別人だと分かる、という程度の粗さで足りる。
KANA_ROMAJI = [
    ("きゃ", "kya"), ("きゅ", "kyu"), ("きょ", "kyo"),
    ("しゃ", "sha"), ("しゅ", "shu"), ("しょ", "sho"),
    ("ちゃ", "cha"), ("ちゅ", "chu"), ("ちょ", "cho"),
    ("にゃ", "nya"), ("にゅ", "nyu"), ("にょ", "nyo"),
    ("ひゃ", "hya"), ("ひゅ", "hyu"), ("ひょ", "hyo"),
    ("みゃ", "mya"), ("みゅ", "myu"), ("みょ", "myo"),
    ("りゃ", "rya"), ("りゅ", "ryu"), ("りょ", "ryo"),
    ("ぎゃ", "gya"), ("ぎゅ", "gyu"), ("ぎょ", "gyo"),
    ("じゃ", "ja"), ("じゅ", "ju"), ("じょ", "jo"),
    ("びゃ", "bya"), ("びゅ", "byu"), ("びょ", "byo"),
    ("ぴゃ", "pya"), ("ぴゅ", "pyu"), ("ぴょ", "pyo"),
    ("っ", ""), ("ー", ""),
    ("あ", "a"), ("い", "i"), ("う", "u"), ("え", "e"), ("お", "o"),
    ("か", "ka"), ("き", "ki"), ("く", "ku"), ("け", "ke"), ("こ", "ko"),
    ("さ", "sa"), ("し", "shi"), ("す", "su"), ("せ", "se"), ("そ", "so"),
    ("た", "ta"), ("ち", "chi"), ("つ", "tsu"), ("て", "te"), ("と", "to"),
    ("な", "na"), ("に", "ni"), ("ぬ", "nu"), ("ね", "ne"), ("の", "no"),
    ("は", "ha"), ("ひ", "hi"), ("ふ", "fu"), ("へ", "he"), ("ほ", "ho"),
    ("ま", "ma"), ("み", "mi"), ("む", "mu"), ("め", "me"), ("も", "mo"),
    ("や", "ya"), ("ゆ", "yu"), ("よ", "yo"),
    ("ら", "ra"), ("り", "ri"), ("る", "ru"), ("れ", "re"), ("ろ", "ro"),
    ("わ", "wa"), ("を", "o"), ("ん", "n"),
    ("が", "ga"), ("ぎ", "gi"), ("ぐ", "gu"), ("げ", "ge"), ("ご", "go"),
    ("ざ", "za"), ("じ", "ji"), ("ず", "zu"), ("ぜ", "ze"), ("ぞ", "zo"),
    ("だ", "da"), ("ぢ", "ji"), ("づ", "zu"), ("で", "de"), ("ど", "do"),
    ("ば", "ba"), ("び", "bi"), ("ぶ", "bu"), ("べ", "be"), ("ぼ", "bo"),
    ("ぱ", "pa"), ("ぴ", "pi"), ("ぷ", "pu"), ("ぺ", "pe"), ("ぽ", "po"),
    ("ぁ", "a"), ("ぃ", "i"), ("ぅ", "u"), ("ぇ", "e"), ("ぉ", "o"),
    ("ゃ", "ya"), ("ゅ", "yu"), ("ょ", "yo"), ("ゔ", "bu"),
]

# 読みと綴りが噛み合わないが、どちらも正しい人物。中国語読み・訳名・
# 称号の付き方で、翻字では一致しようがないもの。見つけるたびに足す。
NAME_EXCEPTIONS = {
    "ganyu": "中国語読み",
    "zhongli": "中国語読み",
    "chun-li": "中国語読み",
    "android-18": "訳名（人造人間18号）",
    "red-blood-cell": "訳名（赤血球）",
    "white-blood-cell": "訳名（白血球）",
    "princess-peach": "姫が princess に移る",
    "march-7th": "訳名（三月なのか）",
    "silver-wolf": "訳名（銀狼）",
}

KATAKANA_ONLY = re.compile(r"^[ァ-ヶー・\s]+$")
HAS_JAPANESE = re.compile(r"[\u3040-\u309f\u4e00-\u9fff]")


def to_romaji(kana: str) -> str:
    for a, b in KANA_ROMAJI:
        kana = kana.replace(a, b)
    return re.sub(r"[^a-z]", "", kana)


def report_names() -> None:
    """キューの名前が Danbooru タグと噛み合っているか。

    人物名を手で書いているので、別人の名前を書いてタグだけ正しい、という
    取り違えが 6 件あった（橘めい・旗彦・日渡茜・鳴子の説明文・雨宮優子・
    詩音）。id をタグから機械的に作るようにしたぶん ids の検査では
    引っかからなくなったので、名前は読みの側から見る。

    カタカナだけの名前は外来語で、読みと綴りが一致しないのが普通なので
    対象から外す（これを入れると 98 件が誤検出になった）。
    """
    payload = yaml.safe_load((ROOT / "data" / "queue.yaml").read_text(encoding="utf-8")) or {}
    entries = payload.get("characters") if isinstance(payload, dict) else payload
    odd, known, skipped = [], [], 0
    for entry in entries or []:
        name = entry.get("name") or ""
        if KATAKANA_ONLY.match(name) or not HAS_JAPANESE.search(name):
            skipped += 1
            continue
        tag = (entry.get("danbooru") or "").split("_(")[0]
        flat = re.sub(r"[^a-z0-9]", "", tag.lower())
        reading = to_romaji(entry.get("kana") or "")
        if not flat or not reading:
            continue
        # 長音や撥音の揺れを吸収するため、4 文字続けて一致する箇所があるかで見る。
        overlap = any(reading[i:i + 4] in flat for i in range(max(1, len(reading) - 3))) or any(
            flat[i:i + 4] in reading for i in range(max(1, len(flat) - 3))
        )
        if overlap:
            continue
        row = f"{entry['id']:24} {name}（{entry.get('work')}） かな={entry.get('kana')} tag={entry.get('danbooru')}"
        if entry["id"] in NAME_EXCEPTIONS:
            known.append(f"{row}  ← {NAME_EXCEPTIONS[entry['id']]}")
        else:
            odd.append(row)
    print(f"\n■ 名前の読みと Danbooru タグが噛み合わない件: {len(odd)}")
    print(f"  対象外（カタカナ名）{skipped} 件／既知の例外 {len(known)} 件")
    for row in odd:
        print("   ", row)
    if odd:
        print("  どちらが正しいか確かめる。訳名や別読みなら NAME_EXCEPTIONS に足す。")


# 125巡目まで、中国作品を入れるたびに ALIASES へ 1 行足していた（崩坏・
# 魔道祖师・绝区零・时光代理人）。126巡目に 天官赐福 で 5 件目が出たので、
# 作品ごとではなく字ごとに揃えることにした。簡体字と日本の字体は NFKC では
# 揃わない。題に出てくる範囲だけを入れる（網羅はしない）。繁体字と日本の
# 新字体が分かれる字（龍／竜 など）は、取り違えるより出し続けるほうがましなので
# 入れていない。
SIMPLIFIED = {
    "时": "時", "赐": "賜", "坏": "壊", "师": "師", "绝": "絶", "风": "風",
    "爱": "愛", "战": "戦", "艺": "芸", "云": "雲", "书": "書", "东": "東",
    "车": "車", "马": "馬", "鸟": "鳥", "长": "長", "门": "門", "开": "開",
    "关": "関", "见": "見", "对": "対", "发": "発", "现": "現", "实": "実",
    "样": "様", "应": "応", "变": "変", "边": "辺", "丽": "麗", "举": "挙",
    "来": "来", "乐": "楽", "义": "義", "习": "習", "乡": "郷", "买": "買",
    "红": "紅", "纪": "紀", "经": "経", "续": "続", "罗": "羅", "声": "声",
    "术": "術", "卫": "衛", "历": "歴", "压": "圧", "厅": "庁", "县": "県",
    "叶": "葉", "号": "号", "吴": "呉", "员": "員", "团": "団", "园": "園",
    "图": "図", "场": "場", "坚": "堅", "执": "執", "报": "報", "拟": "擬",
    "据": "拠", "断": "断", "旧": "旧", "时": "時", "晓": "暁", "术": "術",
    "权": "権", "标": "標", "样": "様", "检": "検", "欢": "歓", "汉": "漢",
    "泪": "涙", "灵": "霊", "烦": "煩", "狱": "獄", "猎": "猟", "环": "環",
    "电": "電", "监": "監", "盘": "盤", "眼": "眼", "矿": "鉱", "离": "離",
    "种": "種", "积": "積", "签": "簽", "简": "簡", "类": "類", "练": "練",
    "组": "組", "统": "統", "绘": "絵", "维": "維", "缘": "縁", "联": "聯",
    "脑": "脳", "艳": "艶", "苏": "蘇", "虽": "雖", "补": "補", "観": "観",
    "觉": "覚", "试": "試", "诗": "詩", "话": "話", "读": "読", "谁": "誰",
    "贵": "貴", "质": "質", "转": "転", "轮": "輪", "辈": "輩", "过": "過",
    "进": "進", "远": "遠", "选": "選", "银": "銀", "锁": "鎖", "阳": "陽",
    "阴": "陰", "际": "際", "难": "難", "顾": "顧", "飞": "飛", "养": "養",
}

GREEK_LOOKALIKE = {
    "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k",
    "Μ": "m", "Ν": "n", "Ο": "o", "Ρ": "p", "Τ": "t", "Υ": "y", "Χ": "x",
}


def loose(text: str) -> str:
    """表記のゆれを潰した比較用の形。

    121巡目まで report_images の中に閉じていた。作品名のゆれ（report_works）でも
    同じ正規化が要るので外へ出した。二箇所に書くと片方だけ直して食い違うので、
    6 類目を足すときもここだけを直す。各規則は実際に偽陽性を見てから足している。

    84巡目に NFKC を通すようにした。マジンガーＺ（全角）と マジンガーZ、
    銀河鉄道９９９ と 銀河鉄道999 のように、同じ題が全角・半角の違いだけで
    別物と判定されていた。NFKC は全角英数を半角へ、半角カナを全角へ揃える。
    """
    out = []
    for ch in unicodedata.normalize("NFKC", text or ""):
        # 簡体字を日本の字体へ寄せる（126巡目。天官赐福 と 天官賜福）
        ch = SIMPLIFIED.get(ch, ch)
        # ハイスクールD×D と ハイスクールDxD のような掛け算記号の違いを吸収する
        if ch in "×✕╳":
            out.append("x")
        elif ch in GREEK_LOOKALIKE:
            # 120巡目。ファ・ユイリィとフォウ・ムラサメ（どちらも肖像は
            # 正しい）が引っ掛かった。AniList の題が 機動戦士Ζガンダム で、
            # Ζ がギリシャ文字のゼータ。こちらは ラテン文字の Z。NFKC は
            # ギリシャ文字をラテン文字へ寄せないので別物と判定される。
            # 見た目が同じ大文字だけを寄せる。
            out.append(GREEK_LOOKALIKE[ch])
        elif ch == "ー":
            # 114巡目。長音符を区切りに使う題があり、そこで食い違っていた。
            # 真・女神転生III NOCTURNE（こちら）と 真・女神転生IIIーNOCTURNE
            # （AniList）。ー は isalnum が真なので非英数の除去では落ちない。
            # 両側から同じように落とすので、落としても取り違えは増えない。
            continue
        elif ch.isalnum():
            out.append(ch.lower())
    return "".join(out)


def report_works(db: dict) -> None:
    """同じ作品が二つの綴りで入っている件。

    121巡目に見つけた。機動戦士Zガンダム の Z がギリシャ文字の記録が 1 件あり、
    作品が 2 件に割れていた。? と ？、! と ！、空白の有無でも同じことが起きる。
    作品数（偏りを見る分母）が水増しされるだけでなく、同一人物の重複を隠す
    （後藤ひとり が 2 件入っていたのは、作品名の ! が片方で全角だったため)。
    """
    groups: dict[str, dict[str, int]] = {}
    for character in db["characters"]:
        work = character.get("work") or ""
        groups.setdefault(loose(work), {}).setdefault(work, 0)
        groups[loose(work)][work] += 1
    split = {k: v for k, v in groups.items() if len(v) > 1}
    print(f"\n■ 同じ作品が二つの綴りで入っている件: {len(split)}（作品 {len(groups)} 件）")
    print("  どちらかに揃える。data/queue.yaml と data/characters_auto.yaml の")
    print("  work 行の両方を直さないと、次の取り込みで戻る。")
    for spellings in split.values():
        order = sorted(spellings.items(), key=lambda kv: -kv[1])
        print("    " + " ／ ".join(f"{w}（{n}名）" for w, n in order))


def report_conflicts(db: dict) -> None:
    """同じ軸の中で両立しない語を同時に持っている人物。

    1 軸 1 ファセットという前提の上では、同じ軸の二つの値が両方立つのは
    どちらかが間違っている。別の軸をまたぐ対比（毒舌 × 敬語のような）は
    緊張であって矛盾ではないので、ここでは数えない。
    """
    elements = {e["id"]: e for e in db["elements"]}
    pairs = {
        tuple(sorted((e["id"], other)))
        for e in db["elements"]
        for other in e.get("contrasts_with") or []
        if other in elements and elements[other]["axis"] == e["axis"]
    }
    hits: dict[tuple[str, str], list[str]] = {}
    for character in db["characters"]:
        own = {item["id"] for item in character.get("elements") or []}
        for a, b in pairs:
            if a in own and b in own:
                key = (elements[a]["name"], elements[b]["name"])
                hits.setdefault(key, []).append(f"{character['name']}（{character.get('work')}）")
    total = sum(len(v) for v in hits.values())
    print(f"\n■ 同じ軸の中で両立しない語を同時に持つ件: {total}")
    for (a, b), who in sorted(hits.items(), key=lambda kv: -len(kv[1])):
        print(f"  {a} × {b}  {len(who)} 名")
        for name in who[:6]:
            print(f"      {name}")


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    db = load_db()
    suggestions = load_suggestions()
    if which in ("all", "run"):
        report_run()
    if which in ("all", "ids"):
        report_ids()
    if which in ("all", "names"):
        report_names()
    if which in ("all", "conflicts"):
        report_conflicts(db)
    if which in ("all", "works"):
        report_works(db)
    if which in ("all", "gaps"):
        report_gaps(db)
    if which in ("all", "axes"):
        report_axes(db)
    if which in ("all", "near"):
        report_near_miss(suggestions)
    if which in ("all", "unmapped"):
        report_unmapped(suggestions)
    if which in ("all", "orphans"):
        report_orphans()
    if which in ("all", "queue"):
        report_queue(db)
    if which in ("all", "images"):
        report_images(db)
    if which in ("all", "thin"):
        report_thin_sample(db)
    if which in ("all", "thresholds"):
        report_thresholds(suggestions)
    if which in ("all", "balance"):
        report_balance(db)
    if which in ("all", "identity"):
        report_identity(db)
    if which in ("all", "chars"):
        report_characters(db)


if __name__ == "__main__":
    main()
