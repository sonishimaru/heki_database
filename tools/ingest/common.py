"""取り込みパイプライン共通処理。

  動画 → scenes.py（カット割り）→ tagger.py（WD-Tagger で外見タグ）
                              → vision.py（Gemini Vision で演技・時空間・非外見軸）
                              → merge.py（統合して characters.yaml の断片を出力）
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DB = ROOT / "docs" / "data" / "db.json"
WD_MAP = Path(__file__).resolve().parent / "wd_map.yaml"

# 画像・タグ集計だけで判定する軸（classify はここへ踏み込めない）。
# 体格・種族・記号職・痕・目の形は appearance 配下だが、公式プロフィールや百科にも
# 明記されるため資料レーン（classify）からも判定を許す。
# 痕を開けたのは、義肢・包帯・目隠しが Danbooru のタグ付与率で閾値に届かず、
# かつ資料レーンからも触れないため、どちらのレーンからも埋まらなかったから。
# 目の形も同じ理由。294 名分の実測（near_miss）で、tsurime は最高 0.20 が 1 件、
# tareme と jitome は 0.15 にすら一度も届かなかった。髪色が 240 件当たるのに
# 目つきが延べ 2 件しか当たらないのは、Danbooru が目つきをそもそも付けないから。
# 閾値を下げても届かないので、レーンを開けるほうを選んだ。
VISUAL_AXES = {
    "appearance.hairstyle",
    "appearance.haircolor",
    "appearance.eyecolor",
    "appearance.face",
    "appearance.parts",
    "appearance.costume",
    "appearance.item",
}
VISUAL_GROUPS = {"appearance"}  # 後方互換（ダッシュボードの表示用）

WEIGHT_ORDER = {"core": 0, "sub": 1, "spice": 2}


def load_db() -> dict:
    if not DB.exists():
        raise SystemExit("docs/data/db.json がありません。先に python3 tools/build.py を実行してください。")
    return json.loads(DB.read_text(encoding="utf-8"))


def vocabulary(db: dict, groups: set[str] | None = None, exclude_axes: set[str] | None = None) -> list[dict]:
    """見出し語の一覧。groups で大分類を絞り、exclude_axes で軸を除外する。"""
    return [
        e
        for e in db["elements"]
        if (groups is None or e["group"] in groups)
        and (exclude_axes is None or e["axis"] not in exclude_axes)
    ]


def vocabulary_block(db: dict, groups: set[str] | None = None, exclude_axes: set[str] | None = None) -> str:
    """モデルに渡す語彙表。id と名前と一行定義だけを、軸ごとにまとめる。"""
    lines: list[str] = []
    current = None
    for e in sorted(vocabulary(db, groups, exclude_axes), key=lambda x: (x["axis"], x["id"])):
        if e["axis"] != current:
            current = e["axis"]
            lines.append(f"\n[{e['group_name']} / {e['axis_name']}]")
        alias = f"（別名: {'・'.join(e['aliases'])}）" if e["aliases"] else ""
        lines.append(f"  {e['id']} = {e['name']}{alias} … {e['summary']}")
    return "\n".join(lines).strip()


def decide_weight(coverage: float, score: float) -> str:
    """カット全体での出現率と最大スコアから比重を決める。

    継続して映っている特徴ほどその人物の骨格に近い、という前提を置いている。
    """
    if coverage >= 0.6 and score >= 0.6:
        return "core"
    if coverage >= 0.25 or score >= 0.85:
        return "sub"
    return "spice"


def confidence_of(score: float) -> str:
    """頻度の帯から信頼度を決める。

    記録に書かれる confidence: low には原因が 2 つある。90巡目に数えると
    1090 語のうち 198 語が「作例が少ない」（merge.py が母数 10 枚未満で
    low に落とした分。note に「（作例 N 枚のみ）」が付く）で、残り 892 語は
    ここで決まる「頻度が 0.45 未満」である。どちらも信頼度は低いが理由が
    違うので、区別したいときは note を見る。
    88巡目に confidence を記録へ書き始めたとき、low はすべて作例の少なさ
    だと思って報告したが、それは誤りだった。
    """
    if score >= 0.75:
        return "high"
    if score >= 0.45:
        return "mid"
    return "low"


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "character"


def yaml_quote(value: str) -> str:
    """YAML のフロー内に置ける形へ。記号を含む場合だけ引用する。"""
    text = str(value).replace("\n", " ").strip()
    if not text:
        return "''"
    if re.search(r"[:\{\}\[\],&\*#\?\|\-<>=!%@`'\"]", text):
        return "'" + text.replace("'", "''") + "'"
    return text


def emit_character_yaml(entry: dict) -> str:
    """characters.yaml にそのまま貼れる形へ整形する。"""
    out = [f"- id: {entry['id']}"]
    for key in ("name", "kana", "work"):
        out.append(f"  {key}: {yaml_quote(entry[key])}")
    if entry.get("year"):
        out.append(f"  year: {entry['year']}")
    if entry.get("author"):
        out.append(f"  author: {yaml_quote(entry['author'])}")
    out.append(f"  summary: {yaml_quote(entry['summary'])}")

    image = entry.get("image") or {}
    if image.get("url"):
        out.append("  image:")
        # analysis と同じ固定列。ここに無いキーは黙って捨てられる（74巡目）。
        # media は 80巡目に足した。肖像の取り違えを後から検出するための出典。
        for key in ("url", "page", "credit", "media"):
            if image.get(key):
                out.append(f"    {key}: {yaml_quote(image[key])}")

    analysis = entry.get("analysis") or {}
    if analysis:
        out.append("  analysis:")
        # キーは固定列。ここに無いキーは黙って捨てられる。73巡目に merge.py へ
        # 「作例」（Danbooru の母数）を足したのに記録へ 1 件も出ず、原因が
        # これだった。単体では数えられていたが、書き出しで落ちていた。
        # 項目を足すときは、この列にも足して、実際に書かれたファイルを見る。
        for key in ("method", "model", "frames", "cuts", "date", "作例", "作画"):
            if analysis.get(key) not in (None, ""):
                out.append(f"    {key}: {yaml_quote(analysis[key])}")

    out.append("  elements:")
    for item in sorted(entry["elements"], key=lambda x: (WEIGHT_ORDER[x["weight"]], x["id"])):
        note = f", note: {yaml_quote(item['note'])}" if item.get("note") else ""
        src = f", src: {item['src']}" if item.get("src") else ""
        # confidence は 88巡目に足した。87巡目に merge.py で母数 10 枚未満の
        # 要素を low に落としたつもりだったが、ここが id/weight/note/src の
        # 4 つしか書いていなかったので記録に 1 件も出ていなかった。
        # analysis（74巡目）と image.media（80巡目）と同じ罠で 3 度目。
        # low 以外は既定なので書かない（既存の記録を無駄に膨らませない）。
        conf = ", confidence: low" if item.get("confidence") == "low" else ""
        out.append(
            f"    - {{id: {item['id']}, weight: {item['weight']}{note}{src}{conf}}}"
        )

    patterns = entry.get("patterns") or []
    out.append(f"  patterns: [{', '.join(patterns)}]")
    return "\n".join(out) + "\n"


# --- Gemini API ---

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_LIST_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"

# 使えるモデル名はキーの世代で変わり、古い名前は予告なく 404 になる。
# 12 巡目に gemini-3.6-pro と gemini-2.5-pro が同時に 404 を返し、資料レーンと
# 識別レーンが両方黙って落ちていた（ワークフローは success を返していた）。
# 4 つのファイルが別々に候補を持っていて食い違っていたので、ここへ集約した。
#
#   PRO   … 判断させるもの（分類・識別）
#   FLASH … 抜き出させるもの（事実の下書き・映像の観察）
# 先頭は世代が変わっても生き残る別名にする。版を打った名前を先頭にしていたら
# 12 巡目に 3.6 系が丸ごと 404 になって両レーンが止まった。
# 後ろの二つは、別名が使えないキーのための保険（ListModels で存在を確認済み）。
PRO_MODELS = ["gemini-pro-latest", "gemini-3.1-pro-preview", "gemini-2.5-pro"]
FLASH_MODELS = ["gemini-flash-latest", "gemini-3-flash-preview", "gemini-2.5-flash"]


def models_for(default: list[str], env_var: str) -> list[str]:
    """環境変数で名指しされていればそれだけ、無ければ既定の候補。"""
    import os

    named = os.environ.get(env_var)
    return [named] if named else list(default)


def list_models(api_key: str) -> list[str]:
    """いま使えるモデル名を引く。候補が全滅したときの診断用。"""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(f"{GEMINI_LIST_ENDPOINT}?key={api_key}", timeout=30) as response:
            payload = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError):
        return []
    return [
        m["name"].removeprefix("models/")
        for m in payload.get("models", [])
        if "generateContent" in (m.get("supportedGenerationMethods") or [])
    ]


def gemini_api_key() -> str:
    import os

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise SystemExit(
            "GEMINI_API_KEY が未設定です。--prompt-only で出したプロンプトを AI Studio に貼り、"
            "応答を --from-json で読み込む方法もあります。"
        )
    return key


class GeminiEmptyResponse(RuntimeError):
    """候補が返らなかった（安全フィルタ等）。モデルを変えても直らないので即座に諦める。"""


class GeminiHTTPError(RuntimeError):
    def __init__(self, code: int, detail: str):
        super().__init__(f"Gemini API エラー {code}: {detail}")
        self.code = code


def call_gemini(model: str, parts: list[dict], schema: dict, api_key: str, temperature: float = 0.2) -> dict:
    """generateContent を叩き、構造化 JSON を返す。"""
    import urllib.error
    import urllib.request

    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": temperature,
            "response_mime_type": "application/json",
            "response_schema": schema,
        },
    }
    request = urllib.request.Request(
        GEMINI_ENDPOINT.format(model=model) + f"?key={api_key}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as err:
        raise GeminiHTTPError(err.code, err.read().decode("utf-8", "replace")[:500])
    candidates = payload.get("candidates") or []
    if not candidates:
        # 安全フィルタでブロックされた場合など。理由を出して呼び出し元に投げる
        reason = (payload.get("promptFeedback") or {}).get("blockReason") or "理由不明"
        raise GeminiEmptyResponse(f"{model} が候補を返しませんでした（{reason}）")
    parts_out = (candidates[0].get("content") or {}).get("parts") or []
    if not parts_out:
        reason = candidates[0].get("finishReason") or "理由不明"
        raise GeminiEmptyResponse(f"{model} の応答が空でした（{reason}）")
    return json.loads(parts_out[0]["text"])


def call_gemini_fallback(models: list[str], parts, schema, api_key: str, temperature: float = 0.2):
    """モデル候補を順に試す。キーの世代によって使えるモデル名が違うため（404 は次候補へ）。

    成功したモデル名と結果のタプルを返す。
    """
    last = None
    for model in models:
        try:
            return model, call_gemini(model, parts, schema, api_key, temperature)
        except GeminiEmptyResponse as err:
            # モデルを変えても同じ結果になるので、traceback を出さずに諦める
            raise SystemExit(str(err))
        except GeminiHTTPError as err:
            last = err
            # 残高切れはモデルを変えても直らない。全候補を回しても同じ答えが返るだけで、
            # 「利用できるモデルがありません」という的外れな結論になるので即座に諦める。
            # 実際に返るのは 402（Payment Required）。429 だろうと決めつけて書いたせいで
            # この分岐は一度も通らず、生の traceback が出たうえに毎回 3 モデル分を
            # 無駄打ちしていた。コードで判定せず、本文の文言も見る。
            if err.code == 402 or ("credits" in str(err) or "billing" in str(err)):
                raise SystemExit(
                    "Gemini の残高が尽きています。AI Studio（https://ai.studio/projects）で"
                    "課金を確認してください。\n" + str(err)[:300]
                )
            if err.code in (404, 429):
                reason = "利用不可" if err.code == 404 else "クォータ超過"
                print(f"  モデル {model} は{reason}（{err.code}）。次の候補を試します。")
                continue
            raise
    # 候補が全滅するのは設定の問題（モデル名が古い）なので、実際に使える名前を出す。
    # 名前が変わったことに気づけず、レーンが黙って落ち続けるのを防ぐため。
    available = list_models(api_key)
    hint = ""
    if available:
        hint = "\nいま使えるモデル: " + ", ".join(available[:20])
    raise SystemExit(f"利用できるモデルがありません: {', '.join(models)}\n{last}{hint}")


def image_part(path) -> dict:
    import base64
    import mimetypes
    from pathlib import Path as _Path

    path = _Path(path)
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    return {
        "inline_data": {
            "mime_type": mime,
            "data": base64.b64encode(path.read_bytes()).decode("ascii"),
        }
    }
