#!/usr/bin/env python3
"""WD-Tagger の外見タグと Gemini Vision の読みを統合し、characters.yaml の断片を出力する。

  python3 tools/ingest/merge.py --tags work/tags.json --vision work/classify.json \
      --name 名前 --work 作品 --kana かな [--append]

比重は「継続して出ている特徴ほど骨格に近い」という前提で決める。
全カットに出続ける髪型は core、一カットだけの小物は spice になる。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

CHARACTERS = common.ROOT / "data" / "characters.yaml"
AUTO_CHARACTERS = common.ROOT / "data" / "characters_auto.yaml"
SUGGESTIONS = common.ROOT / "data" / "suggestions.yaml"
AUTO_HEADER = """# 機械が生成・更新するキャラクター（自動取り込みの下書き）
#
# このファイルは tools/ingest/auto.py が全体を書き直す。手で編集しないこと。
# レビューして採用するときは、そのエントリを data/characters.yaml へ移して磨く。
# 同じ id が characters.yaml にある場合、そちらが優先され、このファイル側は無視される。
"""



def from_tags(tags_path: Path) -> tuple[list[dict], int]:
    """フレームごとのタグを見出し語へ翻訳する。"""
    payload = json.loads(tags_path.read_text(encoding="utf-8"))
    frames = payload["frames"]
    if not frames:
        return [], 0

    mapping = yaml.safe_load(common.WD_MAP.read_text(encoding="utf-8"))
    default_threshold = mapping.get("defaults", {}).get("threshold", 0.35)

    results = []
    for element_id, spec in mapping["elements"].items():
        threshold = spec.get("threshold", default_threshold)
        hits, best_score, best_tag = 0, 0.0, None
        for frame in frames:
            frame_best = 0.0
            frame_tag = None
            for tag in spec["tags"]:
                score = frame["tags"].get(tag, 0.0)
                if score > frame_best:
                    frame_best, frame_tag = score, tag
            if frame_best >= threshold:
                hits += 1
                if frame_best > best_score:
                    best_score, best_tag = frame_best, frame_tag
        if not hits:
            continue
        coverage = hits / len(frames)
        results.append(
            {
                "id": element_id,
                "weight": common.decide_weight(coverage, best_score),
                "confidence": common.confidence_of(best_score),
                "source": "wd-tagger",
                "note": f"{best_tag} {best_score:.2f} / {hits}・{len(frames)}枚",
                "_coverage": round(coverage, 2),
            }
        )
    return results, len(frames)


# 見出し語の候補にならない汎用タグ（構図・ポーズ・背景・画面上の記号など）
GENERIC_TAGS = {
    # --- 132巡目。色＋部位の言い換えと、描画の質感
    "yellow_jacket", "black_bikini", "bear_hair_ornament", "red_hairband",
    "shiny_skin",
    # --- 125巡目。boots は前から GENERIC（履物は見分けに効かないと決めてある）。
    # thigh_boots（白鳥のジュン 0.36・岡めぐみ 0.35）も同じ扱いにする。
    "thigh_boots",
    # --- 123巡目。色＋部位の言い換え（レオタード・ヘルメット・手袋は既に入っている）
    "blue_leotard", "red_helmet", "blue_gloves", "purple_gloves",
    # --- 121巡目 ---
    # (a) 作品固有の種族・装備の呼び名
    "pokemon_(creature)", "draph", "octoling", "inkling", "metamoran_vest",
    "potara_earrings", "conductor_baton", "flat_sign",
    # (b) 色・部位の言い換え（見出し語のほうが先に当たる）
    "yellow_bow", "blue_bodysuit",
    # (c) 作画様式。年代を狙って引くと必ず出るが、人物の要素ではない
    "1980s_(style)",
    "solo", "1girl", "1boy", "2girls", "2boys", "multiple_girls", "multiple_boys",
    "looking_at_viewer", "looking_back", "looking_to_the_side", "smile", "grin",
    "open_mouth", "closed_mouth", "parted_lips", "blush", "teeth", "upper_teeth_only",
    "simple_background", "white_background", "grey_background", "gradient_background",
    "upper_body", "full_body", "cowboy_shot", "portrait", "close-up", "standing",
    "sitting", "holding", "arm_up", "arms_up", "hand_up", "hands_up", "long_sleeves",
    "short_sleeves", "sleeveless", "bare_shoulders", "collared_shirt", "shirt",
    "white_shirt", "black_shirt", "skirt", "black_skirt", "pleated_skirt", "dress",
    "jacket", "pants", "shorts", "thighhighs", "pantyhose", "socks", "shoes", "boots",
    "bangs", "sidelocks", "hair_ornament", "hairclip", "hairband", "ribbon",
    "hair_ribbon", "bow", "hair_bow", "neck_ribbon", "bowtie", "necktie", "jewelry",
    "earrings", "one_eye_closed", "day", "outdoors", "indoors", "sky", "cloud",
    "blurry", "blurry_background", "depth_of_field", "official_alternate_costume",
    "alternate_costume", "cosplay", "chibi", "heart", "sweat", "speech_bubble",
    "signature", "artist_name", "watermark", "twitter_username", "virtual_youtuber",
    "medium_breasts", "cleavage", "navel", "midriff", "floating_hair",
    "breasts", "male_focus", "parted_bangs", "x_hair_ornament", "detached_sleeves",
    "capelet", "white_capelet", "black_necktie", "ringed_eyes", "forked_eyebrows",
    "roswaal_mansion_maid_uniform", "demon_slayer_uniform",
    "nude", "safety_pin", "forehead", "sash", "wide_sleeves", "sweater_vest",
    # 101巡目。dress・sleeveless・bare_shoulders・jacket を既に捨てているので、
    # 同じ系列の言い換えもここで捨てる。retro_artstyle は絵柄のタグで人物の
    # 属性ではなく、gerudo はゼルダの種族名で作品固有。
    "sleeveless_dress", "off_shoulder", "off-shoulder_shirt", "off-shoulder_dress",
    "torn_clothes", "fur-trimmed_jacket", "retro_artstyle", "gerudo",
    # 104巡目。suggestions.yaml の 2 作品以上 59 種を全部見た結果。
    # (a) 既存の見出し語の傘の下にあって足しても実例が増えない綴り。
    #     報告した人物が全員その見出し語を持っていた（102巡目の数え方）。
    "cigar", "obi", "white_robe", "scar_on_chest", "scar_on_arm", "rabbit_tail",
    "fox_boy", "red_wings", "red_eyeliner", "hooded_jacket", "horn_ornament",
    "white_fur",
    # (b) 色や部位を足しただけの言い換え。基の語は既にここか見出し語にある。
    "black_coat", "blue_dress", "brown_hat", "orange_hat", "white_apron",
    "purple_flower", "star_print", "pearl_necklace", "bow_hairband",
    "hair_beads", "hair_stick", "puffy_short_sleeves", "pinafore_dress",
    "multicolored_skin", "two-tone_skin", "colored_extremities", "red_hands",
    # (c) 描き方・表情・持ち物の瞬間で、人物の属性ではない。
    "double-parted_bangs", "bright_pupils", "white_pupils", "eyelashes",
    "surprised", "frown", "v", "sideboob", "holding_ball", "short_eyebrows",
    "official_alternate_hairstyle", "mecha", "arm_cannon", "chest_jewel",
    "traditional_halo", "headgear", "headpiece", "bindi", "cleft_chin",
    "mole_on_neck", "fruit",
    # 117巡目。傘の下（polearm → 得物、arm_tattoo → 刻印）と、色・部位の
    # 言い換えと、jacket の系列。
    "polearm", "arm_tattoo", "cropped_jacket", "red_shorts", "collared_jacket",
    "black_vest", "red_nails", "mole_on_breast",
    # 110巡目。報告した人物が全員その見出し語を持っていた綴りと、
    # 色・部位の言い換えと、絵の瞬間を指すもの。
    "star_earrings", "sheep_horns", "eyeshadow", "bandaid_on_face",
    "green_kimono", "open_kimono", "frilled_sleeves", "red_flower",
    "red_scrunchie", "hair_over_shoulder", "armpits",
    "black_dress", "bamboo", "symbol-shaped_pupils", "cross-shaped_pupils",
    "slit_pupils", "summer_uniform",
    "pink_ribbon", "red_ribbon", "blue_ribbon",
    "ascot", "blue_sailor_collar", "black_thighhighs", "white_thighhighs",
    "paradis_military_uniform", "purple_ribbon", "white_dress", "hat",
    "flower", "hair_flower", "white_flower", "blood", "rei_no_himo",
    "clothing_cutout", "cleavage_cutout", "pencil_dress", "bodysuit",
    "white_bodysuit", "plugsuit_(evangelion)", "mecha_pilot_suit",
    # 13 巡目。未対応タグの報告に溜まっていたが、見出し語にはしない語。
    # 背景・効果（fire, snowing）、Danbooru のメタタグ（1other, other_focus）、
    # 色と衣類の組み合わせだけの語（pink_dress 等）は、誰のことも指さない。
    "open_clothes", "fire", "snowing", "1other", "other_focus",
    "card", "rose", "denim", "bracelet", "polka_dot", "polka_dot_bow",
    "black_ribbon", "pink_dress", "yellow_scarf", "star_hair_ornament",
    "hoop_earrings", "nipples",
    # 14 巡目。髪留めの種類（scrunchie）、効果と背景（smoke）、車種（toyota）、
    # 肌や脚そのもの（thighs）、脱いでいる状態（topless_male）は特徴ではない。
    "scrunchie", "hair_scrunchie", "blue_scrunchie", "smoke", "toyota",
    "jeans", "pink_nails", "thighs", "pelvic_curtain", "spikes",
    "spiked_bracelet", "topless_male",
    # 15 巡目。色と衣類の組み合わせ（brown_jacket 等）、着崩しの状態（open_jacket）、
    # 下着と寝間着（lingerie, negligee）、Danbooru の顔文字タグ（:3）、
    # 服の縁取り（fur_trim）、持っている球（ball）はキャラを指さない。
    "fur_trim", "brown_jacket", "green_cloak", "open_jacket", "negligee",
    "lingerie", ":3", "manly", "ball", "turban", "hair_bell", "single_sidelock",
    # 16 巡目。色と衣類の組み合わせの続き、姿勢（pointing）、
    # 一枚だけ巻くもの（bandana）。american_football_helmet は
    # ヘルメットの見出し語に移したのでここから外す。
    "blue_bow", "red_cape", "white_jacket", "blue_shirt", "striped_necktie",
    "pointing",
    # 17 巡目。Danbooru の作風タグ（bara, blue_theme）、帽子の種類
    # （hat をすでに汎用にしているので揃える）、作り物の角、爪と紐。
    "bara", "blue_theme", "suspenders", "fake_horns", "baseball_cap", "beanie",
    "white_skirt", "green_jacket", "red_gloves", "nail_polish", "thigh_strap",
    # 18 巡目。Danbooru のメタタグ（dated, copyright_name, no_humans,
    # clothes_writing）、腕の飾り、小道具の骨、描き方の選択（asymmetrical_hair）。
    "dated", "copyright_name", "clothes_writing", "no_humans",
    "armlet", "spiked_armlet", "spiked_shell", "skull_head", "animal_skull",
    "asymmetrical_hair",
    # 19 巡目。作品固有の組織の制服（black_order_uniform。ロズワール邸の
    # メイド服と同じ扱い）、競技そのもの（boxing）、描き方の記号（blush_stickers）。
    "black_order_uniform", "boxing", "blush_stickers", "pectorals",
    "green_hat", "miniskirt", "pink_shirt",
    # 20 巡目。色と衣類・髪飾りの組み合わせの続き、記号そのもの（peace_symbol）。
    "pink_bow", "green_skirt", "green_choker", "peace_symbol", "hair_bobbles",
    # 21 巡目。Danbooru の作画メタタグ（monochrome, greyscale）、作品固有の
    # 制服と職種（kissuisou_uniform, nakai_(waitress)）、場面の服（水着）。
    "monochrome", "greyscale", "kissuisou_uniform", "nakai_(waitress)",
    "school_swimsuit", "swimsuit_under_clothes", "red_neckerchief",
    # 22 巡目。作品固有の制服（gem_uniform。ロズワール邸のメイド服と同じ扱い）、
    # 効果（sparkle）、髪のまとめ方の細部、色と手袋の組み合わせ。
    "gem_uniform_(houseki_no_kuni)", "sparkle", "half_updo", "pink_gloves",
    # 23 巡目。tank_top と short_shorts は 3 週間ずっと 2 作品のまま報告に
    # 残っていた。shorts と shirt をすでに汎用にしているので、同じ粒度の
    # 衣類としてここで決める。姿勢（fighting_stance）、作品固有の制服も同じ。
    "tank_top", "short_shorts", "fighting_stance", "aria_company_uniform",
    "long_dress", "blouse",
    # 24 巡目。小道具の本、色と衣類の組み合わせ、帽子の種類（hat を汎用に
    # しているので揃える）。office_lady と hoodie は記号職・服装の候補として
    # 残す（まだ 1 作品）。
    "book", "blue_choker", "blue_necktie", "straw_hat",
    "purple_jacket", "pink_sweater", "pendant",
    "t-shirt", "green_shirt",
    "cross",
    # 25 巡目。一人しか付けない小道具（kamina_shades）、体毛、認識票。
    "kamina_shades", "chest_hair", "dog_tags", "sarashi",
    # 作品固有の制服・装備
    "sailor_senshi_uniform", "checkered_haori", "three-dimensional_maneuver_gear",
    "hairpods", "winter_uniform",
    # 汎用の服飾
    "cardigan", "suit", "blue_jacket", "blue_skirt", "plaid_clothes", "plaid_skirt",
    "puffy_sleeves", "white_ascot", "swimsuit", "bikini",
    # 装飾小物（hair_ornament / jewelry と同類）
    "circlet", "crescent", "crescent_earrings", "red_choker", "gem", "green_gem",
    "brooch", "triangular_headpiece", "white_hairband", "hair_intakes",
    # 作品固有（制服・装備・固有名）
    "super_saiyan", "saiyan_armor", "dragonslayer_(sword)", "flak_jacket",
    "konohagakure_shinobi_uniform", "jujutsu_tech_uniform", "dougi",
    "interface_headset_(evangelion)",
    "print_haori", "red_haori", "kikkoumon", "hair_tubes", "kishimen_hair",
    # 汎用の服飾・装飾
    "necklace", "red_bow", "black_bow", "hat_bow", "red_bowtie", "red_necktie",
    "black_jacket", "red_skirt", "belt", "black_belt", "buttons", "pocket",
    "breast_pocket", "object_in_pocket", "pen_in_pocket", "beads", "wrist_cuffs",
    "detached_collar", "high_collar", "ribbon_trim", "tooth_necklace",
    "formal_clothes", "black_pantyhose", "black_shorts", "apron",
    "leotard", "black_leotard", "strapless_leotard", "strapless", "red_bodysuit",
    "playboy_bunny", "animal_print", "tiger_print", "fake_animal_ears",
    "transparent_background", "cat",
    # 8 巡目: 汎用の服飾・装飾・小道具・背景要素
    "mob_cap", "vest", "sportswear", "mole", "beret", "black_hairband",
    "yellow_hairband", "black_choker", "butterfly_hair_ornament",
    "cube_hair_ornament", "rabbit_hair_ornament", "pink_jacket", "track_jacket",
    "track_suit", "volleyball_uniform", "striped_clothes", "striped_thighhighs",
    "vertical-striped_clothes", "vertical-striped_thighhighs", "lapels",
    "notched_lapels", "zipper", "chain", "crystal", "ice", "bug", "butterfly",
    "food", "card_(medium)", "chess_piece", "king_(chess)", "sprite", "tachi-e",
    "character_name", "amestris_military_uniform",
    "albino",
    # 9 巡目: 作品固有の制服、装飾、露出、ファンアート由来のタグ
    "black_bulls_(emblem)", "clover_print",
    "magatama", "magatama_hair_ornament", "bell", "neck_bell", "hair_rings",
    "sphere_hair_ornament", "tassel", "tassel_earrings", "bead_necklace",
    "feathers", "hat_feather", "hat_flower", "headband", "black_headband",
    "white_ribbon", "neckerchief", "newsboy_cap", "black_hat", "red_hat",
    "black_capelet", "red_jacket", "red_dress", "bridal_gauntlets",
    "single_thighhigh", "bag", "backpack", "black_nails",
    "panties", "underwear", "black_panties", "highleg", "highleg_panties",
    "microskirt", "crop_top", "bodystocking",
    "swept_bangs", "short_bangs", "long_sideburns", "sideburns",
    ":d", "flower-shaped_pupils", "science_fiction",
    "skeleton", "patchwork_skin", "stitches",
    # 二次創作の改変を表すタグ。キャラクター自身の特徴ではない
    "genderswap", "genderswap_(mtf)",
    # 10 巡目
    "star_(symbol)", "star-shaped_pupils", "colored_skin", "lycoris_uniform",
    # 28 巡目。作品固有の制服と小道具、構図・動作・背景、色と衣類の
    # 組み合わせ、下着と水着の種類、帽子の種類。
    # ひげ（mustache 等）・ゴーグル・女装・パーカーはここに入れない。
    # どれも人物の特徴ではあるので、2 作品目が出るまで報告に残して様子を見る。
    "shinda_sekai_sensen_uniform", "wagnaria_uniform", "zero_suit", "namekian",
    "suzume's_chair", "winding_key",
    "aged_up", "parody", "fine_art_parody", "cover", "name_connection",
    "riding", "horseback_riding", "horse", "jumping", "leaning_forward", "kneeling",
    "spread_legs", "straight-on", "mouth_hold", "hand_on_own_neck",
    "hand_on_own_face", "hand_to_own_mouth", "hair_in_own_mouth", "light_smile",
    "partially_shaded_face", "cloudy_sky", "sunlight", "grass", "wind", "bed",
    "pillow", "chair", "bird", "chicken", "no_shoes", "feet", "stomach",
    "fingernails", "skindentation", "border", "white_border", "outside_border",
    "blue_background", "letterboxed",
    "orange_shirt", "yellow_shirt", "red_shirt", "white_pants", "blue_pants",
    "grey_skirt", "black_tank_top", "denim_shorts", "green_dress", "white_socks",
    "sailor_dress", "white_sailor_collar", "blue_serafuku", "dress_shirt",
    "shirt_under_shirt", "sleeveless_shirt", "raglan_sleeves", "juliet_sleeves",
    "center_opening", "red_leotard", "highleg_leotard", "mittens", "brown_mittens",
    "purple_bow", "white_bow", "green_bow", "print_bow", "print_bowtie", "ear_bow",
    "green_ribbon", "purple_scarf", "white_scarf", "blue_hairband",
    "cross_hair_ornament", "food-themed_hair_ornament", "carrot_hair_ornament",
    "skull_hair_ornament", "sphere_earrings",
    "bra", "thong", "thong_panties", "side-tie_panties", "bikini_top_only",
    "one-piece_swimsuit", "competition_swimsuit",
    "military_hat", "kepi", "gakuseibou", "animal_hat",
    "curvy", "thick_thighs", "sugoi_dekai", "white_skin",
    # 30 巡目。作品固有の記号と小道具、背景・効果、帽子、作風。
    # 学校の制服はこの巡で対応表（制服）へ移した。作品固有でも学校でない
    # 衣装は役割の記号なので、これまで通りここに置く。
    "konohagakure_symbol", "butterfly_mode_(naruto)", "gourd", "sand", "petals",
    "swirl", "open-toe_boots", "victorian", "fedora", "top_hat", "monocle_chain",
    # 31 巡目。halo はこの巡で天使の対応から外した（作品の設定で全員に
    # 付くことがある）。帽子の種類と競技名も。
    "halo", "rectangular_halo", "fur_hat", "soccer",
    "white_hat", "white_suit", "pink_bowtie", "baseball_mitt", "pill",
    # 32 巡目。色と衣類の組み合わせ、効果。
    "orange_bodysuit", "black_bodysuit", "black_pants", "blue_fire",
    # 33 巡目。手の形は仕草であって人物の特徴ではない。
    "clenched_hand", "lips", "insect_wings",
    # 36 巡目。色と衣類・靴・ベルト、姿勢と表情の描き方、作風タグ、
    # 前髪と睫毛の描き方、ブルーアーカイブの輪（halo は 31 巡目に外した）、
    # Danbooru の年齢・体型メタ、手に持っているだけの小道具。
    "black_shoes", "sneakers", "buckle", "belt_buckle", "brown_belt",
    "shirt_tucked_in", "checkered_clothes", "checkered_scarf", "striped_panties",
    "nose_blush", "arm_at_side", "hand_on_own_hip", "anger_vein", "barefoot",
    "bare_legs", "ass", "covered_nipples", "no_pants", "tongue",
    "revealing_clothes", "anime_coloring",
    "crossed_bangs", "long_eyelashes", "colored_eyelashes", "curtained_hair",
    "pink_halo", "mechanical_halo",
    "loli", "mature_female", "mature_male",
    "controller", "game_controller", "pen", "holding_pen",
    "stitched_face", "stitched_arm", "stitched_neck",
    # 37 巡目。doll / character_doll は絵の中に人形が写っていることを
    # 言うタグで、人物が人形だという意味ではない。あとは色と下着・靴下。
    "doll", "character_doll", "white_panties", "black_socks",
    # 38 巡目。構図・背景・小道具・表情。hugging_doll と button_eyes は
    # 絵の中の人形の話で、人物の特徴ではない。
    "pantyshot", "sunset", "hugging_object", "hugging_doll", "button_eyes",
    "sketch", "nose", "thumbs_up", "from_side", "happy", "happy_birthday",
    "basketball_(object)",
    # 48 巡目。楽譜の記号は絵の中に音符が描かれているという話で、人物の
    # 特徴ではない（千秋真一から出た）。yandere・crazy_eyes・crazy_smile は
    # 性格の話で、性癖は人の判断でしか付けないので自動の材料にはしない。
    # 服を脱ぐ・見せる系と姿勢・視線・背景も絵の撮り方。
    "musical_note", "beamed_eighth_notes", "treble_clef", "musical_staff",
    "bass_clef", "sixteenth_note",
    "yandere", "crazy_eyes", "crazy_smile",
    "pulling_own_clothes", "opening_own_clothes", "presenting_own_body",
    "flashing", "borrowed_clothes", "string_panties",
    "bare_arms", "arms_at_sides", "tongue_out", "looking_up",
    "outstretched_hand", "black_background", "aqua_jacket", "aqua_pants",
}


def danbooru_sample_size(path: Path) -> int | None:
    """頻度の母数（その人物の solo 投稿数）。

    78 巡目に、実物の応答を見てから書き直した。related_tag の応答は
    top-level に query と post_count を持っている。煉獄杏寿郎の実物はこう。
      {"query": "rengoku_kyoujurou solo", "post_count": 770,
       "tag": null, "wiki_page_tags": []}
    tag が null なので、73 巡目に書いた「related_tags から人物自身のタグを
    探す」は原理的に当たらない。フォールバックの max(post_count) が効いて
    1girl と 1boy の件数を拾っていた（女性キャラ一律 8,721,45x、煉獄
    杏寿郎だけ 7,311,983）。合成した payload で動いても、本物の形が違えば
    何の保証にもならないという失敗だった。

    query に solo が入っているので、母数は「その人物が一人で写っている
    投稿の数」である。頻度もその母数に対する割合なので、表示もそう読む。

    raw_meta は 76 巡目から保存している。それより前に保存された
    danbooru.json には無いので、無ければ None を返す。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    meta = payload.get("raw_meta") or {}
    count = meta.get("post_count")
    return count if isinstance(count, int) else None


# この枚数を下回ると、頻度が割合として意味を持たなくなる。母数が 1 枚なら
# その絵に写っているタグは全部 100% になり、どんな閾値も越える。10 枚を
# 下回ると 1 枚で頻度が 10 ポイント以上動くので、0.35 の線は 4 枚以下で
# 越えられてしまう。87巡目に実測して入れた。消すのではなく、記録に母数を
# 書いて信頼度を下げる（公開済みの 46 件から要素を落とす判断は人に諮る）。
SMALL_SAMPLE = 10


def danbooru_figure_tag(path: Path) -> str | None:
    """その人物の solo 絵に付く 1girl / 1boy の割合。

    90巡目に足した。日次の手順は「作品・年代・性別が偏らないように」と
    言っているのに、性別だけ一度も測れていなかった。AniList の gender は
    記録に残しておらず、取得率も 9 割なので当てにならない。
    Danbooru の 1girl / 1boy は related_tags に必ず出ていて、GENERIC_TAGS に
    入れて捨てていただけなので、割合だけ拾って記録に残す。

    これは「その人物がどう描かれているか」のタグであって、人物の属性を
    こちらで決めるものではない。収録の偏りを数えるためだけに置く。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    freq = {row["name"]: row["frequency"] for row in payload.get("related_tags") or [] if row.get("name")}
    girl, boy = freq.get("1girl", 0.0), freq.get("1boy", 0.0)
    if max(girl, boy) < 0.5:
        return None
    tag = "1girl" if girl >= boy else "1boy"
    return f"{tag} {max(girl, boy):.0%}"


def from_danbooru(path: Path, sample: int | None = None) -> list[dict]:
    """Danbooru の関連タグ頻度（群衆合意）を見出し語へ翻訳する。

    frequency は「そのキャラのタグが付いた投稿のうち、このタグも付いている割合」なので、
    そのまま出現率として扱える。人力タグの合意であり、少数フレームの機械タグより強い。
    ただし母数は人物によって大きく違う。数千枚ある人物もいれば 15 枚の人物もいて、
    後者では基本の語すら閾値に届かない。母数は danbooru_sample_size で記録に残す。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    freq = {row["name"]: row["frequency"] for row in payload["related_tags"] if row.get("name")}
    mapping = yaml.safe_load(common.WD_MAP.read_text(encoding="utf-8"))
    default_threshold = mapping.get("defaults", {}).get("threshold", 0.35)

    mapped_tags = {tag for spec in mapping["elements"].values() for tag in spec["tags"]}
    results: list[dict] = []
    near_miss: list[dict] = []
    for element_id, spec in mapping["elements"].items():
        threshold = spec.get("threshold", default_threshold)
        best_tag, best_freq = None, 0.0
        for tag in spec["tags"]:
            value = freq.get(tag, 0.0)
            if value > best_freq:
                best_tag, best_freq = tag, value
        if best_freq < threshold:
            # 閾値に届かなかったが無視できない頻度のものを記録する。
            # 閾値を勘で下げないための実測値（つり目・ナースが 0 のままの理由を見る）
            if best_freq >= 0.15:
                near_miss.append(
                    {"id": element_id, "tag": best_tag, "frequency": round(best_freq, 4),
                     "threshold": threshold}
                )
            continue
        note = f"danbooru {best_tag} {best_freq:.0%}"
        confidence = common.confidence_of(best_freq)
        if isinstance(sample, int) and sample < SMALL_SAMPLE:
            # 群衆合意ではなく数枚の絵なので、そう読めるように書き残す。
            note += f"（作例 {sample} 枚のみ）"
            confidence = "low"
        results.append(
            {
                "id": element_id,
                "weight": common.decide_weight(best_freq, best_freq),
                "confidence": confidence,
                "source": "danbooru",
                "note": note,
                "_coverage": round(best_freq, 2),
            }
        )
    # 対応表に無い高頻度タグ = 語彙の穴の候補。suggestions として蓄積する
    unmapped = [
        {"tag": name, "frequency": value}
        for name, value in sorted(freq.items(), key=lambda kv: -kv[1])
        if value >= 0.35 and name not in mapped_tags and name not in GENERIC_TAGS
    ][:10]
    near_miss.sort(key=lambda x: -x["frequency"])
    return results, unmapped, near_miss[:10]


def image_from_anilist(path: Path) -> dict:
    """AniList の取得結果から参照用の画像リンクを取り出す。

    画像そのものはリポジトリに置かない。保持するのは URL と出典ページだけで、
    サイト側はクレジットと出典リンクを添えて参照表示する。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    url = payload.get("image")
    if not url:
        return {}
    # AniList の検索は最上位 1 件を無条件に採る（fetch.py の Character(search:)）。
    # 検索名が 1 語だと別作品の同名キャラが返り、肖像が静かに入れ替わる。
    # 記録には URL しか残らないので、後から気付く手がかりが無かった。
    # 80巡目に、その人物が出ている作品名を併せて残すことにした。
    # tools/report.py images が、ここの文字列に作品名が入っていない記録を一覧する。
    titles: list[str] = []
    for node in payload.get("media") or []:
        for key in ("native", "romaji"):
            name = ((node or {}).get("title") or {}).get(key)
            if name and name not in titles:
                titles.append(name)
    media = " / ".join(titles)[:200]
    out = {"url": url, "page": payload.get("url") or "", "credit": "AniList"}
    if media:
        out["media"] = media
    return out


def from_vision(vision_path: Path) -> tuple[list[dict], dict]:
    payload = json.loads(vision_path.read_text(encoding="utf-8"))
    items = [
        {
            "id": item["id"],
            "weight": item["weight"],
            "confidence": item["confidence"],
            "source": "gemini",
            "note": item.get("evidence", ""),
        }
        for item in payload.get("elements", [])
    ]
    return items, payload


def from_traits(path: Path) -> list[dict]:
    """識別レーン（trait.py）の出力。src を knowledge にして他レーンと区別する。

    根拠が外部資料ではなくモデルの作品知識なので、後から一括で外せるように分けている。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [
        {
            "id": item["id"],
            "weight": item["weight"],
            "confidence": item.get("confidence", "mid"),
            "source": "knowledge",
            "note": item.get("evidence", ""),
        }
        for item in payload.get("elements", [])
    ]


def rarity_demote(items: list[dict], db: dict) -> list[dict]:
    """多くの人物が共有する語は、どれだけ強く出ていても比重を下げる。

    比重はもともと「その絵にどれだけ現れたか」で決めていた。だが市丸ギンの
    短髪は 338 名中 129 名が持っていて、どれだけ確実でもその人を指さない。
    識別に効くのは、確実さと珍しさの両方が揃っているものだけ。

    共有率は前回のビルド時点の db.json から採る（取り込みは一人ずつ走るので、
    その時点の全体像はここにしか無い）。上げはせず、下げるだけにしている。
    珍しいものを機械的に持ち上げると、誤判定がそのまま核になってしまうため。

    境目は 338 名時点の実測から引いた。共有率の中央値は 1.5%、上位 1 割の
    境目が 7.4% で、そこから上は急に伸びる:
      短髪 38% / 長髪 36% / 黒髪 25% / 青い目 22% / 制服 18% / 能力者 12%
    5 人に 1 人が持つ語はもう個体差ではなく背景なので、核にも副にもしない。
    """
    total = len(db.get("characters") or []) or 1
    share = {e["id"]: len(e.get("characters") or []) / total for e in db["elements"]}
    for item in items:
        value = share.get(item["id"], 0.0)
        if value >= 0.20:
            cap = "spice"   # 5 人に 1 人以上が持つ。誰のことも指さない
        elif value >= 0.08:
            cap = "sub"     # 上位 1 割の常連。核にはしない
        else:
            continue
        if common.WEIGHT_ORDER[item["weight"]] < common.WEIGHT_ORDER[cap]:
            item["weight"] = cap
            item["note"] = f"{item.get('note', '')}（共有 {value:.0%} のため比重を下げた）".strip()
    return items


def merge(items: list[dict]) -> list[dict]:
    """同じ見出し語が両方から出たら、強いほうの比重を採用してメモを併記する。"""
    merged: dict[str, dict] = {}
    for item in items:
        current = merged.get(item["id"])
        if current is None:
            merged[item["id"]] = dict(item)
            continue
        if common.WEIGHT_ORDER[item["weight"]] < common.WEIGHT_ORDER[current["weight"]]:
            current["weight"] = item["weight"]
        notes = [n for n in (current.get("note"), item.get("note")) if n]
        current["note"] = " / ".join(dict.fromkeys(notes))
        current["source"] = "both"
    return list(merged.values())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tags", type=Path, help="tagger.py の出力")
    parser.add_argument("--danbooru", type=Path, help="fetch.py danbooru の出力（外見の群衆合意）")
    parser.add_argument("--vision", type=Path, help="classify.py の出力")
    parser.add_argument("--traits", type=Path, help="trait.py の出力（識別レーン）")
    parser.add_argument("--anilist", type=Path, help="fetch.py anilist の出力（参照用の画像リンク）")
    parser.add_argument("--name", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--kana", default="")
    parser.add_argument("--year", type=int)
    parser.add_argument("--author", default="")
    parser.add_argument("--summary", default="")
    parser.add_argument("--id", dest="char_id")
    parser.add_argument("--cuts", type=int, help="カット数（scenes.py の cuts.json から）")
    parser.add_argument("--date", default="", help="分析日")
    parser.add_argument("--min-confidence", choices=["low", "mid", "high"], default="low")
    parser.add_argument("--append", action="store_true", help="data/characters.yaml に追記する")
    parser.add_argument("--write-auto", action="store_true", help="data/characters_auto.yaml へ upsert する（自動実行用）")
    args = parser.parse_args()

    if not args.tags and not args.vision and not args.danbooru and not args.traits:
        raise SystemExit("--tags / --danbooru / --vision / --traits のいずれかは必要です。")

    db = common.load_db()
    known = {e["id"] for e in db["elements"]}

    items: list[dict] = []
    frames = 0
    vision_payload: dict = {}
    unmapped: list[dict] = []
    near_miss: list[dict] = []
    if args.tags:
        tag_items, frames = from_tags(args.tags)
        items += tag_items
    if args.danbooru:
        danbooru_items, unmapped, near_miss = from_danbooru(
            args.danbooru, danbooru_sample_size(args.danbooru)
        )
        items += danbooru_items
    if args.vision:
        vision_items, vision_payload = from_vision(args.vision)
        items += vision_items
    if args.traits:
        items += from_traits(args.traits)

    unknown = sorted({i["id"] for i in items if i["id"] not in known})
    items = [i for i in items if i["id"] in known]

    order = {"low": 0, "mid": 1, "high": 2}
    dropped_low = [i for i in items if order[i["confidence"]] < order[args.min_confidence]]
    items = [i for i in items if order[i["confidence"]] >= order[args.min_confidence]]

    merged = rarity_demote(merge(items), db)
    if not merged:
        raise SystemExit("採用できる要素がありませんでした。閾値を下げるか、フレームを見直してください。")

    methods = sorted({i["source"] for i in merged})
    entry = {
        "id": args.char_id or common.slugify(args.name),
        "name": args.name,
        "kana": args.kana or args.name,
        "work": args.work,
        "year": args.year,
        "author": args.author,
        "summary": args.summary or vision_payload.get("summary", "") or "（要記入）",
        "analysis": {
            "method": "+".join(methods),
            "model": (vision_payload.get("_meta") or {}).get("model", ""),
            "frames": frames or None,
            "cuts": args.cuts,
            "date": args.date,
            "作例": danbooru_sample_size(args.danbooru) if args.danbooru else None,
            "作画": danbooru_figure_tag(args.danbooru) if args.danbooru else None,
        },
        # 88巡目に confidence を足した。ここは 4 つめの固定列だった。
        # merge.py が confidence を付け、merge() も保っていたのに、記録を
        # 組み立てるこの行で id/weight/note の 3 つに作り直していたので
        # 落ちていた。両端（merge.py の算出と common.py の書き出し）を
        # 別々に試して、繋ぎ目を試していなかった。
        "elements": [
            {
                "id": i["id"],
                "weight": i["weight"],
                "note": i["note"],
                **({"confidence": i["confidence"]} if i.get("confidence") == "low" else {}),
            }
            for i in merged
        ],
        "patterns": [],
    }
    if args.anilist and args.anilist.exists():
        image = image_from_anilist(args.anilist)
        if image:
            entry["image"] = image

    if args.write_auto:
        # 今回動いたレーンの要素だけを置き換え、動かなかったレーンの前回結果は引き継ぐ。
        # （外見だけの再取得で、前回の分類結果や summary を消さないため）
        for element, item in zip(entry["elements"], merged):
            element["src"] = item["source"]
        existing = []
        if AUTO_CHARACTERS.exists():
            existing = yaml.safe_load(AUTO_CHARACTERS.read_text(encoding="utf-8")) or []
        previous = next((e for e in existing if e.get("id") == entry["id"]), None)
        if previous:
            new_lanes = {element["src"] for element in entry["elements"]}
            new_ids = {element["id"] for element in entry["elements"]}
            for old in previous.get("elements") or []:
                if old.get("src") and old["src"] not in new_lanes and old["id"] not in new_ids:
                    entry["elements"].append(old)
            if entry["summary"] in ("", "（要記入）"):
                entry["summary"] = previous.get("summary", entry["summary"])
            if not entry.get("image") and previous.get("image"):
                entry["image"] = previous["image"]
            entry["patterns"] = previous.get("patterns") or []
            lanes = sorted({element.get("src", "?") for element in entry["elements"]})
            entry["analysis"]["method"] = "+".join(lanes)
        entry["analysis"]["method"] = (entry["analysis"]["method"] or "") + "+auto"
        existing = [e for e in existing if e.get("id") != entry["id"]]
        existing.append(entry)
        existing.sort(key=lambda e: e["id"])
        AUTO_CHARACTERS.write_text(
            AUTO_HEADER + "\n" + "\n".join(common.emit_character_yaml(e) for e in existing),
            encoding="utf-8",
        )
        print(f"data/characters_auto.yaml を更新しました（{entry['id']} / {len(merged)} 要素）")

        # 語彙の穴を suggestions に蓄積（人がレビューして見出し語に昇格させる）
        new_tags = vision_payload.get("new_tags") or []
        existing_s = []
        if SUGGESTIONS.exists():
            # 語彙の穴の蓄積は付帯的な出力なので、壊れていても本体は止めない
            try:
                existing_s = yaml.safe_load(SUGGESTIONS.read_text(encoding="utf-8")) or []
            except yaml.YAMLError as err:
                print(f"警告: {SUGGESTIONS} を読めないので作り直します（{err.__class__.__name__}）")
                existing_s = []
        # 古い行はまず必ず落とす。この 1 行を「提案が残っているとき」の条件の
        # 中に置いていたせいで、汎用へ移して提案が空になった人物の古い行が
        # 消えずに残り続けていた。2026-11-12 の全件取り直しのあと、48巡目で
        # 汎用へ移した yandere・crazy_eyes・pulling_own_clothes・aqua_jacket が
        # 報告にまだ出ていて、提案ファイルの日付だけ 11-03 のままだったので
        # 気付いた。報告が嘘をつくので、同じ語を何度もレビューすることになる。
        before = len(existing_s)
        existing_s = [s for s in existing_s if s.get("id") != entry["id"]]
        dropped = before != len(existing_s)
        if unmapped or new_tags or near_miss:
            existing_s.append(
                {
                    "id": entry["id"],
                    "name": entry["name"],
                    "date": (entry.get("analysis") or {}).get("date", ""),
                    "unmapped_danbooru": unmapped,
                    "near_miss": near_miss,
                    "new_tag_proposals": new_tags,
                }
            )
        if dropped or unmapped or new_tags or near_miss:
            existing_s.sort(key=lambda s: s["id"])
            header = (
                "# 語彙の穴の候補（自動蓄積。tools/ingest/merge.py --write-auto が更新する）\n"
                "#\n"
                "# unmapped_danbooru: 対応表に無かった高頻度タグ。見出し語に昇格させるなら\n"
                "#   data/elements/ に追加し、wd_map.yaml に対応を書く。\n"
                "# new_tag_proposals: classify が語彙に無いと判断した概念の提案。\n"
                "# near_miss: 対応はあるが閾値に届かなかったもの（実測値）。閾値を勘で\n"
                "#   動かさないための材料。tools/report.py が集計する。\n"
                "# 採用・却下は人が決める。処理済みのエントリは消してよい。\n\n"
            )
            SUGGESTIONS.write_text(header + yaml.safe_dump(existing_s, allow_unicode=True, sort_keys=False), encoding="utf-8")
            print(f"  語彙の穴の候補 → data/suggestions.yaml（未対応タグ {len(unmapped)} / 新語提案 {len(new_tags)}）")
        return 0

    text = common.emit_character_yaml(entry)
    if args.append:
        with CHARACTERS.open("a", encoding="utf-8") as fh:
            fh.write("\n" + text)
        print(f"data/characters.yaml に追記しました（{len(merged)} 要素）")
    else:
        print(text)

    print(f"\n# 内訳: " + ", ".join(f"{k} {sum(1 for i in merged if i['weight'] == k)}" for k in ("core", "sub", "spice")), file=sys.stderr)
    if unknown:
        print(f"# 語彙にない id を破棄: {', '.join(unknown)}", file=sys.stderr)
    if dropped_low:
        print(f"# 確度が足りず除外: {', '.join(i['id'] for i in dropped_low)}", file=sys.stderr)
    if vision_payload.get("space_time"):
        print(f"# 空間・時間: {vision_payload['space_time']}", file=sys.stderr)
    for tag in vision_payload.get("new_tags", []):
        print(f"# 新語の提案: {tag['name']}（{tag.get('axis','?')}）… {tag.get('reason','')}", file=sys.stderr)
    print("# patterns は自動では決めない。性癖の成立は人が判断すること。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
