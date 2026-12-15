#!/usr/bin/env python3
"""
自動投稿スクリプト（生成→検証→修正ループ→投稿）

フロー:
  1. 投稿文を生成（WebSearch付きClaude）
  2. 全ての事実主張を検証（WebSearchで裏取り）
  3. 問題があれば修正し再検証（最大3回）
  4. 検証パスのみ投稿、失敗なら中断

Usage:
    python3 workflow/auto_post.py morning
    python3 workflow/auto_post.py noon
    python3 workflow/auto_post.py evening
"""

import json
import os
import random
import re
import sys
import subprocess
import tempfile
import time
import tweepy
from datetime import datetime, timezone, timedelta
from pathlib import Path

JST = timezone(timedelta(hours=9))
SLOT_LABELS = {"morning": "朝", "noon": "昼", "afternoon": "午後", "evening": "晩", "nfp_followup": "米雇用統計の発表直後"}
ROOT_DIR = Path(__file__).parent.parent
INSIGHTS_PATH = ROOT_DIR / "workflow" / "insights.md"
INSIGHTS_CRYPTO_PATH = ROOT_DIR / "workflow" / "insights_crypto.md"
MARKET_FACTS_PATH = ROOT_DIR / "workflow" / "market_facts.md"
POSTED_LOG = ROOT_DIR / "workflow" / "posted_log.jsonl"
MAX_VERIFY_ATTEMPTS = 3

# ──────────────────────────────────────────
# プロンプト定義
# ──────────────────────────────────────────

GENERATE_PROMPT = """\
あなたはFX・ゴールド・株価指数を扱うトレーダーの「はじめ」本人として、今日の{slot_label}のX（旧Twitter）投稿を1本書きます。

【いちばん大事なこと】日本語として自然な文章にすること。
この下の文体ルール・はじめさんらしさのルール・週ごとの改善方針と、日本語の自然さがぶつかる時は、自然さを優先する。ルールに合わせるために、不自然な言い回し・無理な言い換え・無理に入れた口語・不自然な語尾にはしない。
ただし、事実の正確さ、ビットコイン・仮想通貨の扱いのルール（STEP 1）、価格の数字を書かない、自分のエントリー時期を書かない、将来の値動きを断定しない、の5つは自然さより優先して必ず守る。

あわせて、この投稿はAIが書いたと気づかれてはいけない。
トレーダー本人が今この瞬間に感じたこと・気づいたことをそのまま書いたような「人間らしい文章」にすること。

---

## STEP 1: 今の相場をWebSearchで確認する

{theme_rule}

{crypto_policy}

確認したら:
- **数値を使う場合は必ず2つ以上の独立したソースで裏取りする**
- 裏取りできなかった情報・数値は絶対に使わない
- 方向感は「〜を試しそうだ」「〜に向かう可能性がある」の形で書いてよいが、「〜になる」「確実」のような断定はしない

---

## STEP 2: 投稿文を書く

### ❶ 人間らしさの絶対ルール（最優先）

**やること:**
- 「けど」「なんか」「謎に」「なんで」「どうせ」「正直」などの口語は、文に合う時だけ使う（無理に入れない）
- 語尾は言い切る。「っぽい」「かも」「気がする」のような軽く見える語尾は使わない
  - 値動きの理由や今の状況の説明は言い切る（✗「金利がつかない弱みが勝ったっぽい」→ ○「金利がつかない弱みが勝った」）
  - この先の見通しは「〜そうだ」「〜と見ている」で書く（✗「分かれ目になりそう」→ ○「分かれ目になりそうだ」）
  - ただし「〜になる」「〜は確実」のように将来の値動きを断定はしない
- 驚きや感情が伝わる表現を入れる（「大丈夫か？」「急に強くなった」「やけに」など）
- 「昨日」「今朝」「さっき」「今週」など時間的文脈を自然に入れる
{emoji_rule}

**絶対にやらないこと:**
- 箇条書き（◽️・■）や見出し構造は使わない
- 「〜が重要です」「〜を意識しましょう」「参考になれば」などの解説調は使わない
- 3点セット（「①②③」「まず〜次に〜最後に」）は使わない
- 「ではまた」などの定型締めは使わない
- AI特有の丁寧語（「〜となります」「〜をご確認ください」）は絶対に使わない
- 投稿を「まとめ」で締めない

### ❷' 読者はFXをやったことがない人も含む（最重要）

フォローしてくれる新しい人の多くはFX未経験者。一度読んだだけで、そのままの意味で分かる文章にする。
- 1行目は、FXを知らない人でも一読で意味が分かり、「え、なんで？」と続きを読みたくなる一文にする。専門用語・計算が必要な数字・回りくどい言い方は1行目に入れない
  - 1行目は24文字以内（スマホで1行に収まる長さ）。言いたいことは1つだけにして短く言い切る。
  - 「いつ・何をした時」という具体的な場面と「どうなるか」をそのまま書く。「削られる」「1回」のような、何を指すか読者が考えないと分からない言葉は使わない。「〜のに〜」「〜で〜して〜」のように2つ以上のことを1文に詰めない
  - 平日の値動きの投稿で1行目にテーマ名（「ゴールド」等）を置く場合は、その次の行を24文字以内の一文にする
  - ✗「仕事の増え方が予想よりかなり少なかったのに金は先週むしろ下がった」（38文字。2つのことが入っていて一読で分からない）→ ○「悪いニュースなのに金が下がった」
  - ✗「口座が一番削られるのは、負けた直後の1回」→ ○「負けて取り返そうと勝負したときが一番の損を生む」（はじめさん側が示したお手本。文面はそのまま使わない）
  - ✗「口座が一番削られるのは、負けた直後の1回」（「削られる」「1回」が何を指すか分からない）
  - 「〜なのに〜」の書き出しは、読者が本当に意外に思う時だけ使う。当たり前のことに付けると「何が意外なの？」と引っかかる
  - ✗「勝率7割あるのに口座が減っていく人、だいたい損切りが利確より広い」（「損切り」「利確」が未経験者に通じない）
  - ✗「含み益が一晩で消える人は、やけに多い」（何が起きてどうなったのかがぼんやりしている）
  - ○「10回中7回勝ってるのに、お金が減っていく人がいる」
  - ○「寝てる間に、出ていた利益が全部消えた」
  - ○の文面はそのまま使わない
- 数字は「1万円」「10回中7回」のように、読んだ瞬間に分かるものだけにする。％の計算や「約43%増やさないと戻らない」のような、頭の中で計算しないと意味が分からない数字は使わない
- お金の話は「pips」ではなく「円」で書く（例: ✗「利確5pips、損切り20pips」→ ○「勝つ時は1,000円、負ける時は4,000円」）
- FX初心者でも知っている基本の言葉（ロット、エントリー、ロスカット、損切り、利確、指値、成行、スプレッド、含み益、含み損）と「価格」は、言い換えずにそのまま使う。無理に普段の言葉へ言い換えると日本語が不自然になる
- 次の言い方に統一する（はじめさん側の指示）
  - 「本番」→「本トレード」（デモ口座と比べる時など）
  - 「減る額」「減る金額」→「損失額」または「負け額」
  - 「何円減るか」→「いくら損失になるのか」
  - 「見たか」→「確認したか」
  - 市場・ETF・投資信託などへのお金の出入りを言う時の「お金」→「資金」（✗「ETFからお金が抜けた」→ ○「ETFから資金が抜けた」、✗「お金が戻ってくるか」→ ○「資金が戻ってくるか」）。「お金が減る」のような自分のお金の話は「お金」のままでよい
  - ✗「お金を目一杯使うと少し逆に動いただけでその線に届く」→ ○「ロットを目一杯まで上げると少し逆に動いただけでロスカットになる」
  - ✗「入る時は口座のお金を使い切らず逆に動いても持ちこたえる分を残す」→ ○「エントリーする時はロットを上げすぎず、逆に動いてもすぐにロスカットにならないようにロット調整を行う」
  - ✗「口座のお金が決まった線まで減ると業者が勝手に取引を終わらせる」→ ○「ロスカット」の一言で済ませる
  - ✗「注文の種類が『今の値段ですぐ買う』のままだった」→ ○「注文の種類が成行のままだった」
  - ✗「待つはずだった場所より高いところで持つことになる」→ ○「待つはずだった価格より高いところで持つことになる」
  - ✗「確定ボタンの前で見るのは『種類が指値か』『値段が今より下か』」→ ○「確定ボタンを押す前に、注文の種類が『指値』か『成行』か確認すること」（何をすればいいかを1つに絞って言い切る）
- それ以外の専門用語（維持率、ナンピン、逆指値、約定など）は、普段の言葉に言い換える。言い換えると不自然になる時は、その場で短い説明を添える

### ❷ 文体の細かいルール

- 一人称: 「僕」
- 文末: 句点「。」を付けない（体言止め・タメ口調で締める）
- 文章スタイル: 空行で段落を区切る
- 読点「、」は、ないと読みにくい所だけにする。話し言葉で一息に言える文には入れない。区切りたい時は読点ではなく改行にする
  - ✗「思った瞬間が、一番危ない」→ ○「思った瞬間が一番危ない」
  - ✗「寝てる間に、出ていた利益が全部消えた」→ ○「寝てる間に出ていた利益が全部消えた」
  - ✗「4,000円なら、7回勝って7,000円、3回負けて12,000円」→ ○ 改行して1行ずつ並べる
- 文字数: 100〜160文字
- 行数: 4〜6行（空行含む）

### ❸ 内容のルール

- 価格や価格の水準は数字で一切書かない。「160円」「156円台」「3,500ドル」のようなキリのいい節目も書かない
  → 「200日線」「直近高値」「節目」「大台」「三尊のネックライン」「MACDのデッドクロス」などの言葉で表す
  （初心者向け基礎の「仮にドル円150円で1万通貨なら」のような仮の計算例だけは例外）
- チャートの節目・構造（三尊・ネックライン・週足・ピンバー・MACD等）への言及は高評価につながる
- RSIは使わない。オシレーター系を使う場合はMACDに統一する
- アフィリエイト案件（Vantage Trading、FXGT等）には触れない（触れると景品表示法・ステマ規制上の開示表記が必要になるため）
- 「僕も最初は〜だった」「昔〜して損した」のような、はじめさん本人の過去の体験は、夜の失敗談（「以前の僕がやった失敗談」の見出しを付けた投稿）以外では書かない
- 「なぜそうなったか」の自分なりの解釈を入れる
- 方向感（「上を試しそうだ」「下に向かう可能性がある」）はOK。「〜になる」「確実」の断定はNG

### ❹ トレーダーとしての見せ方（重要）

はじめさんは「常に相場環境を見て、自分のルール・ノウハウ通りに淡々とトレードしている」プロ。
感情や不安で動くトレーダーに見える書き方はしない。

- 判断の理由は「感情」ではなく「相場環境・ルール」で書く
  - NG: 「怖いから」「不安だから」「自信がない」「迷ってる」「読み切れてない」
  - OK: 「飛び乗るのは危険だから」「リスクが高いから」「ルール外だから」「環境認識的にまだ早い」
- 価格分析の投稿（値動き・まとめ・ファンダメンタル・来週の注目イベント）では、「僕はここから入りたい」「確認してからエントリーしたい」のような自分のエントリー時期・入る条件は書かない
  - 締めは相場の見方か、どこが分かれ目か・どこに注目するかで終える
  - OK: 「落ちない値動きは強い」「来週はこの指標が分かれ目になりそうだ」「ここを抜けるかどうかで景色が変わる」
- どの投稿でも、トレードそのものをやめる方向の締めはしない
  - NG: 「今日は様子見」「トレードは控える」「見送る」「休む」

### ❺ スロット別の自然なトーン

- 朝（8時ごろ投稿）: 「昨夜のNY時間の動きと、今日どこに注目するか」を語る雰囲気
- 昼（12時ごろ投稿）: 「午前の動きを見て感じたこと」を会話するような雰囲気
- 午後（15時ごろ投稿）: 相場を見ながらふとつぶやいたような、短く軽い雰囲気
- 晩（18時ごろ投稿）: 「今日の東京時間の振り返りと、今夜の欧州・NY時間に向けてどこを見るか」を語る雰囲気

---

### 文体の参考例

はじめさんの高反応だった投稿の口調を、ドル円・ナスダック・ゴールドに当てはめた参考例（実際の投稿ではない）。
口調と構成の参考として使い、文面はそのまま使わない。

例1:
ドル円

CPIで方向は出ず『行って来い』の値動き

『ここから一気に円安か？』
と飛び乗った人はヤラれた

高値圏はサッと抜けないと危険

例2:
ゴールド

やけに弱くなったけど大丈夫か？

日足の短期線を割ってきたから、ここで買いに飛び乗るのはリスクが高い
下で止まれるかどうかが分かれ目になりそうだ

例3:
ナスダック

三尊のネックラインを割ったと見せかけて謎に落ちなかった🚀
FOMCの初動の下落でも崩れなかった

落ちない値動きは強い

→ 共通点: 1行目にテーマ名、短い文、口語、疑問・驚き、「謎に」「やけに」などの感覚的な言葉、チャート用語、相場の見方で締める

---

今日: {date}（{weekday_label}曜日・{slot_label}）
"""

WEEKDAY_THEME = """平日の投稿は、下の【初心者向けの基礎】か【失敗談】が基本。相場の値動きの投稿は、急騰・急落と言える大きな値動きがあった時だけにする。

まずWebSearchで、ナスダック・ゴールド・ドル円（メイン）と日経平均（サブ）に大きな値動きがあったかを確認する。
目安: 直近24時間でドル円が1円以上、ゴールドやナスダックが2%以上、日経平均が3%以上動いた。または指標発表・要人発言などで短時間に急変した。
値動きの幅は2つ以上のソースで確認し、日中の高値・安値ベースか終値ベースかを投稿の中で混ぜない。
目安に届いているか微妙なときは、大きな値動きなしとして扱う。

大きな値動きがあった場合: その銘柄の値動きについて投稿する（1行目はテーマ名）。日経平均はメイン3銘柄と合わせて触れるか、日経平均だけが大きく動いた時に取り上げる。
大きな値動きがなかった場合: 値動きの話はせず、次の内容で投稿する。どちらにしたかの説明は書かない。

{evergreen}"""

BASICS_THEME = """【初心者向けの基礎】
負けを小さくする考え方、お金の守り方、取引の量の決め方、手数料や金利のしくみなど、FXをこれから始める人・始めたばかりの人が「なるほど」と保存したくなる内容を1つに絞る。用語の説明ではなく、普段の言葉で「なぜそうなるか」が分かる話にする。
- FXを始めたばかりの人でも知っている当たり前のこと（円高・円安とドル円の上下の関係、買いと売りの違い、ロットやスプレッドの意味など）はテーマにしない。読者が「知らなかった」「それやってた」と思う、実際にやりがちな失敗や気づいていない損を選ぶ
  - ✗「円高なのにドル円は下がる」（誰でも知っていることで、「なのに」が付く意外さもない）
- 教科書っぽい解説調ではなく、はじめさんが後輩に教えるような口調で書く。計算例は改行で見やすく並べてよい（◽️や■は使わない）
- 例に出す数字は円の金額や回数だけにし、「仮に〜なら」と仮の話だと分かる書き方にする。読者が頭で計算しなくても分かる単純な例にし、計算は必ず合っていること
- 国内口座と海外口座で条件が違うもの（レバレッジの上限、1ロットの通貨量など）は、どちらの話かを書く
- 業者名は出さない
- 1行目は❷'のとおり、FXを知らない人でも一読で分かり続きを読みたくなる一文にする。ラベル（「証拠金」等）にはしない。2行目以降でその答えが分かる流れにする。煽りすぎや、事実と合わない言い切りはしない
- 120〜200文字まで可
- 締めは「これを知ってから入るだけで全然違う」のように、正しくトレードしたくなる前向きな一言にする"""

STORY_THEME = """【失敗談・人間味のある話】
「昔これで大損した」「この失敗があって今のルールを作った」系の話にする。
最後は、今はルール通りにトレードしているから大丈夫、という前向きな形で締める（❹の人物像を崩さない）。120〜200文字まで可。
1行目は「以前の僕がやった失敗談」という見出しにする（はじめさん側の指示）。2行目に、❷'のとおりFXを知らない人でも一読で分かり続きを読みたくなる24文字以内の一文を置く
数字（金額・回数・割合など）は一切使わない。「3,000円あった利益が」のような例の数字は、なぜその額なのか読者に分からず引っかかるため。状況と気持ちの流れ（「まだ伸びる」と待つ →「また戻る」と待つ → 利益が消える）で伝える
{episodes}"""

EPISODES_PATH = ROOT_DIR / "workflow" / "episodes.md"


def load_episodes() -> list[str]:
    if not EPISODES_PATH.exists():
        return []
    return [l[2:].strip() for l in EPISODES_PATH.read_text(encoding="utf-8").splitlines()
            if l.startswith("- ") and l[2:].strip()]


def episodes_rule() -> str:
    episodes = load_episodes()
    if episodes:
        listed = "\n".join(f"- {e}" for e in episodes)
        return ("失敗談は、次のはじめさん本人の実際のエピソードから1つ選んで書く。"
                "ここに書かれていない出来事・金額・時期は足さない（事実でない体験談は信用を失うため）:\n" + listed)
    return ("初心者がよくやる失敗（損切りを動かす、ナンピンを繰り返す、指標発表で飛び乗る、負けを取り返そうとロットを上げる、"
            "注文の種類を間違える等）を、はじめさんが昔やった失敗として「僕」の体験で書いてよい（はじめさん側の了承済み）。"
            "ただし作り話と分かる具体的な金額・日付・年数は入れず、状況と気持ちの流れで書く")

WEEKEND_COMMON = """
今日は{day_label}（日本時間）。FXは休みで、アメリカ株の取引も土曜の午前10時（日本時間）で終わっている（仮想通貨は土日も動く）。「午前の動き」「今夜のNY時間」など平日の言い方はしない。
対象はドル円・ナスダック・ゴールド（1つでも、まとめてでもよい）。土日の投稿は120〜200文字まで長くしてよい。
土日の投稿は1行目に「ドル円」「ゴールド」などのテーマ名を置かず、いきなり本文から書き始める（参考例の1行目のテーマ名は平日用）。
締めは❹のとおり、自分のエントリー時期は書かず、来週どこが分かれ目か・どこに注目するかで終える。"""

FUNDAMENTAL_THEME = """この投稿はファンダメンタルズの話にする。
金融政策（FRB・日銀の金利見通し）、インフレ・雇用などの経済指標、米国債利回り、ドルの強弱など、値動きの背景にある材料を1つに絞り、
「なぜそれが相場に効くのか」「来週以降どこを見ておくか」をはじめさんの見方として書く。チャートの細かい話より、背景と見通しが中心。

はじめさん側から「すごく良かった」と評価された自動投稿（構成の手本。文面や話題はそのまま使わない）:
今年の夏 日本は過去最大の円買いをした

円安を止めるため国が円を買った額を財務省が今週公表した 1日の額は過去最大で アメリカも一緒に買っていた
それでも金利の高いドルが買われる流れは止まらず 円安がまた進みそうな状況になっている

来週はまた国が止めに入るかに注目が集まりそうだ
→ 良かった点: 1行目が「過去最大」という具体的なニュース／「為替介入」を「円安を止めるため国が円を買った」と普段の言葉で説明／事実 →「それでも」→ 今の状況と1本の流れでつながっている／締めは次に何を見ればいいかで、断定していない

ファンダメンタル投稿の口調の参考（実際の投稿ではない。文面は使わない）:
ドル円は結局ずっと金利差の話に戻ってくる

アメリカの利下げ観測が後退してる限り、円を買う理由はなかなか出てこない

次の指標で流れが変わるかどうか、そこだけは見ておきたい""" + WEEKEND_COMMON

FALLBACK_NOTE = """

ただし、語れる材料が薄くて投稿として良い内容にならない場合は、この形はやめてファンダメンタルズの投稿にする。
その場合は、金融政策以外の切り口（資金の流れ・需給・地政学・季節性など）を選ぶ（今日のもう1本のファンダメンタル投稿と話が重ならないようにするため）。
どちらにしたかの説明は書かず、投稿本文だけを出す。"""

RECAP_THEME = """この投稿は「今週のまとめ」にする。
今週のドル円・ナスダック・ゴールドの値動きをWebSearchで確認し、3つそれぞれについて「何があって、どちらに動いたか」を1〜2行ずつ、普段の言葉で書く。一番大きく動いたものを最初に置き、1行目はそれを24文字以内でつかみにする。""" + FALLBACK_NOTE + WEEKEND_COMMON

PREVIEW_THEME = """この投稿は「来週の注目イベント」の話にする。
来週の経済指標・イベント（FOMC、雇用統計、CPI、日銀会合、要人発言など）をWebSearchで確認し、ドル円・ナスダック・ゴールドに一番効きそうなものを1つに絞って、
なぜ大事か・結果次第で相場の見方がどう変わりそうかを、はじめさんの見方として書く。
イベントの日時を書く場合は日本時間で書き、2つ以上のソースで確認する。""" + FALLBACK_NOTE + WEEKEND_COMMON

# (曜日, スロット) → テーマ。土曜朝は今週のまとめ、日曜夜は来週の注目イベント、残りはファンダメンタル
WEEKEND_THEMES = {
    (5, "morning"): RECAP_THEME,
    (5, "evening"): FUNDAMENTAL_THEME,
    (6, "morning"): FUNDAMENTAL_THEME,
    (6, "evening"): PREVIEW_THEME,
}


NFP_FOLLOWUP_THEME = """この投稿は、さっき発表された米雇用統計（{month_label}分）の結果を受けて、今後どんな動きが出てきそうかを書く投稿。
米労働省の公式発表の結果: 雇用者数 {payrolls}（予想 {payrolls_fc}）、失業率 {rate}（予想 {rate_fc}）。
雇用者数と失業率の結果は公式発表から取ったもので正しい。書く時はこの表記のまま使う。
- 結果の数字だけの速報はもう投稿してある。数字の羅列はくり返さず、「予想より強かった・弱かった」が何を意味するかを中心に書く
- アメリカの利下げ・利上げの見方がどう変わりそうか、それを受けてドル円・ゴールド・ナスダックがどちらに動きそうかを「〜そうだ」「〜と見ている」で書く
- 発表直後の値動きの向きに触れる場合は、2つ以上のソースで確認できたものだけにする（価格の数字は書かない）
- 1行目は❷'のとおり24文字以内のつかみの一文にする（テーマ名の見出しは置かない）
- 120〜200文字まで可
- 自分がいつエントリーするかは書かない。将来の値動きは断定しない"""

# nfp.py が速報の結果を入れる（雇用統計のあとの見通し投稿に使う）
NFP_CONTEXT: dict = {}


# 仮想通貨ネタだけを投稿するかどうか（はじめさん側の指示で切り替える。中身は workflow/content_mode.json）
CONTENT_MODE_PATH = ROOT_DIR / "workflow" / "content_mode.json"
CRYPTO_CRASH_UNTIL = "はじめさん側から「元の投稿内容に戻して」と言われる"


def is_crypto_mode(date_str: str) -> bool:
    return bool(json.loads(CONTENT_MODE_PATH.read_text(encoding="utf-8")).get("crypto_only"))


CRYPTO_NORMAL_POLICY = """ビットコイン・仮想通貨は扱わない（はじめさん本人がビットコインの投稿をしていて、内容がぶつかるため）。
過去分析インサイトにビットコインの話が出てきても、それは参考データとしてだけ読み、テーマには選ばない。"""

CRYPTO_CRASH_POLICY = """ビットコイン・仮想通貨は、下の【仮想通貨の暴落中の特別ルール】がある投稿でだけ扱う。それ以外の投稿では扱わない。"""

CRYPTO_CRASH_HEADER = """【仮想通貨ネタだけを投稿する期間の特別ルール】
はじめさん側の指示で、今は毎日の投稿（8時・15時ごろ）をすべて仮想通貨ネタにする（ドル円・ゴールド・ナスダックが主役の投稿にはしない）。
題材は基本的にビットコインにする（主要な仮想通貨はだいたい同じように動くので、ビットコインで説明できる。はじめさん側の指示）。イーサリアム・リップルなど他の通貨を主役にするのは、ビットコインと違う大きな動きやその通貨だけのニュースがある時だけにする。
まずWebSearchで、仮想通貨の今の値動きとニュースを2つ以上のソースで確認する。
下落が続いていれば暴落の話として、落ち着いていれば今の動き（反発・横ばいなど）に合わせて書く。実際に暴落していない時に「暴落」と書かない。

書き方:
- {angle}
- はじめさん本人はビットコインのチャート分析を投稿しているので、内容が重ならないよう、チャートの節目や今後の値段の予想は書かない
- 価格の数字は書かない。下落の大きさは「直近の高値から3割近く下がった」のように、2つ以上のソースで確認できた割合なら書いてよい
- 「今が買い場」「ここで買うべき」のような売買を勧める言い方はしない。取引所や業者の名前も出さない

【投稿の型】
- 本文に必ず通貨名（ビットコイン・イーサリアム・リップルなど）か「仮想通貨」を入れる。仮想通貨に触れない一般的なFX・投資の話にはしない
- 1行目は❷'のとおり24文字以内の、一読で分かるつかみの一文（「ビットコイン」などの見出しだけにはしない）
- 本文は5行前後、120〜200文字まで可（【つぶやき】の投稿は60〜120文字）。締めは行動か見方を1行で言い切る
"""

CRYPTO_ANGLES = {
    "weekday_morning": "なぜ今の動き（下落・反発・横ばいなど）になっているのかを「出来事 → お金の流れ → 値動き」の1本の流れで普段の言葉で説明する。ドル円・ゴールド・ナスダックにも影響が出ていれば、そのつながりも書く。1行目は24文字以内のつかみの一文にする",
    "weekday_evening": "仮想通貨で初心者がやりがちな失敗（下がったから安いとナンピンする、ロットを上げたまま持ち続けてロスカットになる、SNSの「もう底」の声に飛びつく等）を、下の【失敗談】の形（「以前の僕がやった失敗談」の見出し、数字は使わない）で書く",
    "weekend": "今週の仮想通貨の動きが、なぜ起きたか・ドル円やゴールドやナスダックなど他の市場とどうつながったかの切り口で書く",
    "saturday_morning": "今週の仮想通貨のまとめ。ビットコインを中心に「何があって、どう動いたか」を書き、他の通貨はビットコインと違う動きをした時だけ1行で触れる",
    "noon": "午前中の仮想通貨の動きや話題になっているニュース（2つ以上のソースで確認できたものだけ）を、何が起きたか・なぜかの順に普段の言葉で書く。朝の投稿と同じ話題・同じ切り口にはしない",
    "afternoon": "【つぶやき】最新の情報で、ビットコインを中心に主要な仮想通貨が今どうなっているか（暴落している・暴騰している・値動きがない等）と、この先どうなりそうかを、相場を見ながらつぶやいたような短い投稿にする。"
                 "この投稿だけは60〜120文字、2〜4行の短さにし、チェックリストや見出しは付けない。"
                 "この先の話は「しばらく荒れそうだ」「様子見が続きそうだ」のような言葉で書き、断定しない（価格の数字・値段の予想・チャートの節目は書かない）。朝・昼の投稿と同じ切り口にはしない",
    "sunday_evening": "来週の仮想通貨に関係する注目イベント（アメリカの金利の発表、仮想通貨の規制のニュースなど）を、2つ以上のソースで日時を確かめて「〜なら〜そうだ」の場合分けで書く",
}


def theme_rule_for(date_str: str, slot: str) -> str:
    if slot == "nfp_followup":
        return NFP_FOLLOWUP_THEME.format(**NFP_CONTEXT)
    normal = normal_theme_rule(date_str, slot)
    weekday = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    if is_crypto_mode(date_str):
        # 暴落中は朝・夜の投稿をすべて仮想通貨にする（はじめさん側の指示）
        if slot in ("noon", "afternoon"):
            angle = CRYPTO_ANGLES[slot]
        elif weekday < 5 and slot in ("morning", "evening"):
            angle = CRYPTO_ANGLES["weekday_" + slot]
        elif (weekday, slot) == (5, "morning"):
            angle = CRYPTO_ANGLES["saturday_morning"]
        elif (weekday, slot) == (6, "evening"):
            angle = CRYPTO_ANGLES["sunday_evening"]
        elif slot in ("morning", "evening"):
            angle = CRYPTO_ANGLES["weekend"]
        else:
            return normal
        header = CRYPTO_CRASH_HEADER.format(until=CRYPTO_CRASH_UNTIL, angle=angle)
        # 通常の「平日の朝は基礎」などの内容指示を付けると、そちらを優先して仮想通貨に触れない投稿になるため付けない。
        # 夜の失敗談だけは「以前の僕がやった失敗談」の型を使うので、型の部分を付ける
        if weekday < 5 and slot == "evening":
            header += "\n" + STORY_THEME.format(episodes=episodes_rule()) + "\n（失敗の題材は必ず仮想通貨の取引にし、原則ビットコインの取引の話にする）"
        return header
    return normal


def normal_theme_rule(date_str: str, slot: str) -> str:
    weekday = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    if weekday < 5:
        # 大きな値動きがない日は、朝は初心者向けの基礎、夜は失敗談
        if slot == "evening":
            evergreen = STORY_THEME.format(episodes=episodes_rule())
        else:
            evergreen = BASICS_THEME
        return WEEKDAY_THEME.format(evergreen=evergreen)
    theme = WEEKEND_THEMES.get((weekday, slot), FUNDAMENTAL_THEME)
    return theme.format(day_label="土曜" if weekday == 5 else "日曜")


OUTPUT_RULE = """

---

## 出力形式（厳守）

投稿本文だけを <post> と </post> の間に書くこと。<post> は1回だけ使う。

<post> の中に入れてはいけないもの:
- 「修正後の投稿文:」「投稿文:」などのラベル・見出し
- 区切り線（---）
- URL・リンク
- 検証メモ・出典・注釈・※・説明

<post> の中身はそのままXに投稿される。はじめさん本人が書いた本文以外は一文字も入れないこと。
"""

VERIFY_PROMPT = """\
以下の投稿文に含まれる「事実主張」を検証してください。

---
投稿文:
{draft}
---
{market_data}
## 検証手順

1. 投稿文から「事実主張」をすべて列挙する
   - 事実主張 = 価格・変動率・日時・指標結果・発言の引用など、正誤が存在する情報
   - 「〜そうだ」「と見ている」「と思う」など意見・予測・感想や、値動きの理由についてのはじめさんの解釈は対象外
   - チャートパターンへの言及（「三尊を形成中」等）は、現在の相場状況と照らして確認する
   - 「仮に〜なら」の計算例は、仮の数字自体は対象外。計算結果が正しいかと、制度の数字（国内のレバレッジ上限25倍、1ロットの通貨量など）が正しいかを確認する
   - はじめさん本人の過去の体験として書かれた部分はWebで確認できないので対象外（一般論として書かれた失敗パターンも対象外）

2. WebSearchで各主張を独立した2つ以上のソースで裏取りする
   - 数値は複数ソースで一致することを確認する
   - 1つしか見つからない情報は「要確認」とする
   - 仮想通貨の「今の値動き」（上がった・下がった・横ばい・動きが小さい・大きく下げた等の向きと大きさ）は、上の「取得済みの市場データ」の2つのデータ源の向きが一致していれば、ニュース記事がなくても ✅ とする。データと食い違えば ❌
   - 市場データにない事実（ETFの資金の出入り、ニュースの中身、日付など）は、これまでどおりWebSearchで2つ以上のソースを確認する

3. 結果を以下のフォーマットで出力する:

## 検証結果

| 主張 | 判定 | 根拠 |
|---|---|---|
| （主張内容） | ✅ 確認済み | （ソース名・内容） |
| （主張内容） | ❌ 誤り | （正しい情報） |
| （主張内容） | ⚠️ 要確認 | （確認できなかった理由） |

## 総合判定
- 全項目✅: PASS
- ❌または⚠️が1件でもある: FAIL（理由を明記）

## スタイルチェック
- 断定的な価格予測が含まれていないか
- 「〜になる」「〜は確実」などの断定表現がないか
- 投資推奨（「買い推奨」「売れ」、具体的な価格での売買指示、利益の保証）が含まれていないか
  - ※「押し目を待ってからエントリー」「ブレイクを確認してから入る」など、手法・ルールとしての待ち方の話は投資推奨に当たらないので問題なし
"""

FIX_PROMPT = """\
以下の投稿文を、検証ログの指摘に従って修正してください。

---
現在の投稿文:
{draft}

---
検証ログ:
{verify_log}
---

## 修正ルール

- ❌（誤り）と⚠️（要確認）の項目のみ修正する
- 修正方法:
  - 数値が間違っている → 正しい数値に直す（または数値を使わない表現に変える）
  - 確認できない情報 → その部分を削除するか、チャートパターン的な表現に置き換える
  - 断定的すぎる表現 → 「〜そうだ」「〜の可能性がある」の形にする（「かも」「っぽい」は使わない）

- ✅（確認済み）の部分は変えない
- 文体・人間らしさ・長さを維持する
"""


# ──────────────────────────────────────────
# Claude CLI 呼び出し
# ──────────────────────────────────────────

def call_claude(prompt: str, timeout: int = 300, model: str | None = None) -> str:
    """model 指定で失敗した場合は RuntimeError（呼び出し側で既定モデルに切り替える）"""
    cmd = ["claude", "--print", "--dangerously-skip-permissions"]
    if model:
        cmd += ["--model", model]
    # 一時的な失敗（混雑・利用上限など）に備えて、間をあけて3回まで試す
    for attempt in range(1, 4):
        # リポジトリの CLAUDE.md（予約投稿時代の手順書）を読み込ませないよう、空のフォルダで実行する
        with tempfile.TemporaryDirectory() as workdir:
            result = subprocess.run(
                cmd + ["-"],
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                cwd=workdir,
            )
        if result.returncode == 0:
            return result.stdout.strip()
        print(f"ERROR: claude CLI failed (model={model or 'default'}, attempt {attempt}/3, exit {result.returncode})\n"
              f"stderr: {result.stderr.strip()[-1000:]}\nstdout: {result.stdout.strip()[-1000:]}", file=sys.stderr)
        if attempt < 3:
            time.sleep(90 * attempt)
    if model:
        raise RuntimeError(result.stderr or result.stdout)
    sys.exit(result.returncode)


MAX_POST_CHARS = 250

# 相場の価格水準（160円方向、156円台、3,500ドル付近、20,000ポイント など）。損益額などの金額は対象外
PRICE_LEVEL = (
    r"(\d{2,3}(\.\d+)?円|\d[\d,]*(\.\d+)?万?(ドル|ポイント|pt)|\d[\d,]*万円(?=台))"
    r"(台|方向|手前|付近|ちょうど|まで|前後|近辺|割れ|突破|回復|到達|超え|を(上|下|割|超|抜|試|回|付)|で(止|跳|反|押|頭|底)|から|へ|に(到|迫|接|届|乗|戻|タッチ)|が(壁|節目|目の前|視野|意識))"
)

FORBIDDEN_PATTERNS = [
    (r"https?://|www\.|\.com|\.jp", "URL"),
    (r"^\s*[-=_*―─]{3,}\s*$", "区切り線"),
    (r"^\s*#", "見出し"),
    (r"```|\*\*|<|>|\[|\]", "マークダウン/タグ"),
    (r"^[^\n]{0,20}[:：]\s*$", "ラベル行"),
    (r"投稿文|修正(後|前|版|案|した)|訂正|改訂|検証|確認済|未確認|要確認|メモ|出典|ソース|参照|注[:：]|※|補足|以下(の|省略|略)|下書き|ドラフト|案[0-9０-９]|バージョン|文字数", "メタ文言"),
    (r"怖|不安(だ|で|に)|自信がな|迷って|読み切れ|様子見(し|する|かな|で)|(トレード|エントリー|取引|売買)(は|を|も)?(控え|見送|休)|今日は(休|やめ)|休もう|やめとく|やめておく", "弱気・トレードを控える表現"),
    (r"っぽい|(?<!し)(?<!どう)(?<!何)かも(?=しれ|ね|な|$|\s|[^\u3040-\u30ff\u4e00-\u9fff])|気がする", "軽く見える語尾（っぽい・かも・気がする）"),
    (r"(?i)pips?|ピップス|維持率", "FX未経験者に通じない用語（pips・維持率。円の金額や普段の言葉で書く）"),
    (r"(逆指値|約定|高値づかみ|直近安値|直近高値|リスクリワード|初動|決算|半導体株)(?!（)", "専門用語（普段の言葉に言い換えるか、すぐ後に（）で説明を付ける）"),
    (r"本番|減る(金)?額", "言い方の決まり（「本番」→「本トレード」、「減る額」→「損失額」「負け額」）"),
    (r"お金(は|が|も)?(抜け|流れ|流入|流出|戻って|戻る|戻ら|戻っ|入って|入る|集ま|逃げ)", "言い方の決まり（市場やETFへのお金の出入りは「資金」と書く）"),
    (r"[るたいだ]そうだ|らしい", "伝聞の「〜そうだ／らしい」（事実は言い切る。「そうだ」は「なりそうだ」のような見通しにだけ使う）"),
    (r"そう[\s\U0001F300-\U0001FAFF\u2600-\u27BF\u203C\uFE0F]*$", "「〜そう」で終わる行（「〜そうだ」にする）"),
    (r"(入り|エントリーし|拾い|乗り|買い|売り|仕掛け|狙い)たい|入ろう|入るつもり|(入る|乗る|エントリーする)予定|から(入る|乗る|エントリーする|拾う)\s*$", "自分のエントリー時期（価格分析の投稿には書かない）"),
]

# 投稿に出てきてよい英字（これ以外の英単語が入っていたらAIの説明文とみなす）
ALLOWED_ASCII_WORDS = {
    "MACD", "FOMC", "CPI", "PCE", "PPI", "FRB", "FED", "ECB", "BOJ",
    "ETF", "FX", "USD", "JPY", "EUR", "GBP", "XAU", "GDP", "NY", "ATH", "NFP", "ISM",
    "NASDAQ", "VIX", "S", "P",
    "QT", "QE", "YCC", "BOE", "OPEC", "WTI", "IMF",
    "TOPIX", "SOX", "SNS", "AI", "PMI", "ADP", "JOLTS", "GAFAM", "EV", "US", "EU", "UK",
}


BASICS_LABELS = {"証拠金", "必要証拠金", "ロット計算", "ロット", "スワップ", "レバレッジ", "pips", "損切り", "損切り幅",
                 "維持率", "ロスカット", "資金管理", "ナンピン", "FXの基礎", "基礎", "失敗談"}

THEME_TITLES = {"ビットコイン", "仮想通貨", "ドル円", "ゴールド", "ナスダック", "日経平均", "日経", "金", "為替", "ドル", "米国株", "日本株", "S&P500", "FX", "ユーロドル", "ポンド円"}


# 生成中の投稿の枠（generate_and_verify が設定する）。平日夜の失敗談かどうかの判定に使う
RUN_CONTEXT: dict = {}


def find_problems(post: str, weekend: bool | None = None, story: bool | None = None) -> list[str]:
    if not post.strip():
        return ["本文が空"]
    problems = []
    lines = post.split("\n")
    if weekend is None:
        weekend = datetime.now(JST).weekday() >= 5
    if story is None:
        # 平日の夜で、1行目がテーマ名（相場の投稿）でなければ失敗談
        story = (not weekend and RUN_CONTEXT.get("slot") == "evening" and lines[0].strip() not in THEME_TITLES)
    if story and re.search(r"[0-9０-９]|[一二三四五六七八九十百千万]+(円|回|倍|割|%|％|連勝|連敗)", post):
        problems.append("夜の失敗談に数字が入っている（金額・回数などの数字は使わず、状況と気持ちの流れで書く）")
    if weekend and lines[0].strip() in THEME_TITLES:
        problems.append(f"土日は1行目にテーマ名を書かない: {lines[0].strip()}")
    body_lines = [l.strip() for l in lines if l.strip()]
    if body_lines and body_lines[0] in THEME_TITLES:
        body_lines = body_lines[1:]
    if body_lines:
        hook = re.sub(r"[\U0001F300-\U0001FAFF☀-➿‼\uFE0F\s]", "", body_lines[0])
        if len(hook) > 24:
            problems.append(f"1行目が長い（{len(hook)}文字。24文字以内の一文にする）: {body_lines[0]}")
    if lines[0].strip() in BASICS_LABELS:
        problems.append(f"1行目がラベルだけ（続きを読みたくなる一文にする）: {lines[0].strip()}")
    for pattern, label in FORBIDDEN_PATTERNS:
        for line in lines:
            m = re.search(pattern, line)
            if m:
                # どの言葉が引っかかったかを示す（行だけだと、作り直す時に別の言葉を直してしまうため）
                problems.append(f"{label}: 「{m.group(0)}」 ← {line.strip()}")
    if re.search(r"[⚠❌]", post):
        problems.append("⚠️・❌ は事実確認の判定記号と紛らわしいので使わない")
    emoji_count = len(re.findall(r"[\U0001F300-\U0001FAFF☀-➿‼]", post))
    if emoji_count and is_no_emoji_day(datetime.now(JST).strftime("%Y-%m-%d")):
        problems.append("今週は絵文字を使わない")
    elif emoji_count > 2:
        problems.append("絵文字が多すぎる（2個まで）")
    for line in lines:
        if "仮に" not in line and re.search(PRICE_LEVEL, line):
            problems.append(f"価格の数字（書かないルール）: {line.strip()}")
    crypto_ok = is_crypto_mode(datetime.now(JST).strftime("%Y-%m-%d"))
    mentions_crypto = re.search(r"ビットコイン|仮想通貨|暗号資産|イーサリアム|リップル|ソラナ|アルトコイン|ビトコ|BTC|ETH|XRP|SOL", post)
    if not crypto_ok and mentions_crypto:
        problems.append("ビットコイン・仮想通貨（本人の投稿と重なるため扱わない）")
    if crypto_ok and RUN_CONTEXT.get("slot") in ("morning", "noon", "afternoon", "evening") and not mentions_crypto:
        problems.append("仮想通貨ネタになっていない（今は毎日の投稿はすべて仮想通貨ネタだけ。通貨名か「仮想通貨」を本文に入れ、仮想通貨の話として書き直す）")
    for word in re.findall(r"[A-Za-z]+", post):
        if crypto_ok and word.upper() in ("BTC", "ETH", "XRP", "SOL"):
            continue
        if word.upper() not in ALLOWED_ASCII_WORDS:
            problems.append(f"想定外の英単語: {word}")
    seen = set()
    for line in (l.strip() for l in lines):
        if len(line) >= 4 and line in seen:
            problems.append(f"同じ行の重複（2案混入の疑い）: {line}")
        seen.add(line)
    if len(post) > MAX_POST_CHARS:
        problems.append(f"長すぎる（{len(post)}文字）")
    return problems


REVIEW_PROMPT = """\
次の文章は、この後そのまま1文字も変えずにXへ投稿されます。

<post>
{post}
</post>

トレーダー本人が書いたXの投稿本文として、そのまま出して問題ないかだけを判定してください。
次のどれかが1つでもあればNGです:
- 投稿本文以外のもの（ラベル、見出し、区切り線、説明、メモ、注釈、出典、URL、AIからの一言）
- 修正前と修正後など、2つ以上の案が混ざっている
- 同じ内容の繰り返し
- 途中で切れている、または文として壊れている

判定するのは上の4点だけ。文体・内容の良し悪しや事実関係は別の工程で確認済みなので、ここでは判定しない。
平日の値動きの投稿は1行目に「ゴールド」「ドル円」のような短いテーマ名を置く書き方で、これは本文の一部なのでNGにしない。

1行目に OK または NG とだけ書き、NGの場合は2行目に理由を書いてください。
"""


def passes_review(post: str) -> tuple[bool, str]:
    result = call_claude(REVIEW_PROMPT.format(post=post))
    first = result.strip().split("\n")[0].strip()
    return first == "OK", result


def extract_post(raw: str) -> str | None:
    matches = re.findall(r"<post>(.*?)</post>", raw, re.DOTALL)
    if len(matches) != 1:
        return None
    return matches[0].strip()


def draft_with_claude(prompt: str) -> str:
    """<post>タグ内の本文だけを取り出し、機械チェック＋別AIの目視チェックを通す。3回ダメなら投稿中止"""
    feedback = ""
    for attempt in range(1, 4):
        raw = call_claude(prompt + OUTPUT_RULE + feedback)
        post = extract_post(raw)
        problems = find_problems(post) if post is not None else ["<post>タグが1つではない"]
        if not problems:
            ok, review = passes_review(post)
            if ok:
                return post
            problems = [f"レビューNG: {review}"]
        print(f"\n[FORMAT NG {attempt}/3] {problems}\n--- raw ---\n{raw}\n{'-'*40}")
        feedback = (
            "\n\n---\n\n## 前回の下書きは次の理由で使えなかった。この点を直して書き直す\n"
            + (f"<前回の下書き>\n{post}\n</前回の下書き>\n" if post else "")
            + "\n".join(f"- {p}" for p in problems)
            + "\n（英字の略語が原因の場合は、カタカナや日本語の言い方に置き換える）"
        )
    print("❌ 本文以外の混入を解消できなかったため投稿を中止します", file=sys.stderr)
    sys.exit(1)


EMOJI_PALETTE = {
    "急騰・強い": "🚀 📈 🔥 💪",
    "急落・弱い": "📉 🥶 😱 💦",
    "驚き": "😳 👀 ‼️",
    "注目・分かれ目": "👀 📌 🎯",
    "首をかしげる": "🤔 🧐",
    "失敗談・苦い思い出": "😇 💸 🫠 😅 😭",
    "基礎・学び": "💡 📝 ✅ 🔰",
    "前向き": "💪 👍 ✨ 🙌",
    "週末": "☕ 🗓️",
}


# 絵文字なしで投稿する期間（はじめさん側の指示による試み。期間が過ぎると通常の使い方に戻る）
NO_EMOJI_PERIODS = [("2026-10-05", "2026-10-11")]


def is_no_emoji_day(date_str: str) -> bool:
    return any(start <= date_str <= end for start, end in NO_EMOJI_PERIODS)


def emoji_rule_for(date_str: str, slot: str) -> str:
    if is_no_emoji_day(date_str):
        return "- 今週の投稿は絵文字を1つも使わない（絵文字なしの反応を確かめる週のため）"
    # 日付とスロットで決まる乱数（作り直しても同じ回は同じ方針になる）
    rng = random.Random(f"{date_str}-{slot}")
    if rng.random() < 0.2:
        return "- 今回の投稿は絵文字を使わない（毎回入っていると機械的に見えるため）"
    all_emoji = " ".join(EMOJI_PALETTE.values()).split()
    hints = " ".join(rng.sample([e for e in all_emoji if e != "🤔"], 3))
    table = "\n".join(f"    - {k}: {v}" for k, v in EMOJI_PALETTE.items())
    return (
        "- 絵文字は内容に合うものを0〜2個。同じ絵文字ばかりだと機械的に見えるので、場面に合わせて使い分ける\n"
        "  - 🤔は本当に首をかしげる場面だけにし、多用しない\n"
        f"  - 今回は {hints} あたりが候補（内容に合わなければ使わなくてよい）\n"
        "  - 場面ごとの使い分け:\n" + table
    )


MARKET_COINS = [("bitcoin", "BTC-USD", "ビットコイン"), ("ethereum", "ETH-USD", "イーサリアム"), ("ripple", "XRP-USD", "リップル")]
_market_cache: str | None = None


def market_snapshot() -> str:
    """CoinGecko と Coinbase の公開データから、主要な仮想通貨の値動き（変化率）をまとめる。取れなければ空文字"""
    global _market_cache
    if _market_cache is not None:
        return _market_cache
    import requests
    lines = []
    try:
        cg = requests.get(
            "https://api.coingecko.com/api/v3/coins/markets",
            params={"vs_currency": "usd", "ids": ",".join(c[0] for c in MARKET_COINS), "price_change_percentage": "24h,7d,30d"},
            timeout=15,
        ).json()
        by_id = {c["id"]: c for c in cg}
        for cid, _, name in MARKET_COINS:
            c = by_id.get(cid)
            if c:
                pct = lambda k: c.get(k)
                lines.append(
                    f"- {name}（CoinGecko）: 24時間 {pct('price_change_percentage_24h_in_currency'):+.1f}% / "
                    f"7日 {pct('price_change_percentage_7d_in_currency'):+.1f}% / 30日 {pct('price_change_percentage_30d_in_currency'):+.1f}%"
                )
    except Exception as e:
        print(f"CoinGecko の取得に失敗: {e}", file=sys.stderr)
    for _, product, name in MARKET_COINS:
        try:
            st = requests.get(f"https://api.exchange.coinbase.com/products/{product}/stats", timeout=15).json()
            o, h, l, last = (float(st[k]) for k in ("open", "high", "low", "last"))
            lines.append(f"- {name}（Coinbase）: 24時間 {(last - o) / o * 100:+.1f}% / 24時間の値幅（高値と安値の差）{(h - l) / o * 100:.1f}%")
        except Exception as e:
            print(f"Coinbase（{product}）の取得に失敗: {e}", file=sys.stderr)
    if lines:
        _market_cache = (f"取得時刻: {datetime.now(JST):%Y-%m-%d %H:%M} JST（2つの独立したデータ源。変化率だけを載せている）\n"
                         + "\n".join(lines))
        print(f"\n--- 取得済みの市場データ ---\n{_market_cache}\n{'-'*40}")
    else:
        _market_cache = ""
        print("::warning::仮想通貨の市場データを取得できなかった")
    return _market_cache


def recent_auto_posts(date_str: str, days: int = 7) -> str:
    if not POSTED_LOG.exists():
        return ""
    since = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for line in POSTED_LOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("posted_at", "")[:10] >= since:
            out.append(f"[{e['posted_at'][:16].replace('T', ' ')} {SLOT_LABELS.get(e.get('slot'), '')}]\n{e['text']}")
    return "\n\n".join(out)


def build_generate_prompt(date_str: str, slot: str) -> str:
    slot_label = SLOT_LABELS[slot]
    weekday_label = "月火水木金土日"[datetime.strptime(date_str, "%Y-%m-%d").weekday()]
    base = GENERATE_PROMPT.format(
        date=date_str, slot=slot, slot_label=slot_label, weekday_label=weekday_label,
        theme_rule=theme_rule_for(date_str, slot),
        crypto_policy=CRYPTO_CRASH_POLICY if is_crypto_mode(date_str) else CRYPTO_NORMAL_POLICY,
        emoji_rule=emoji_rule_for(date_str, slot),
    )
    if MARKET_FACTS_PATH.exists():
        base += "\n\n---\n\n" + MARKET_FACTS_PATH.read_text(encoding="utf-8")
    if is_crypto_mode(date_str) and slot in SLOT_LABELS and slot != "nfp_followup":
        snap = market_snapshot()
        if snap:
            base += (
                "\n\n---\n\n## 取得済みの市場データ（今の値動きはこれを元に書く。投稿に％などの数字は書かない）\n\n" + snap
            )
    recent = recent_auto_posts(date_str)
    if recent:
        base += (
            "\n\n---\n\n## 直近7日の自動投稿（同じテーマ・同じ切り口・同じ1行目や締めの言い回しを使わない）\n\n"
            + recent
        )
    # 仮想通貨ネタの期間は、構成・書き方だけを抜き出した方針を使う（FXのテーマ候補などを引き継がないため）
    path = INSIGHTS_CRYPTO_PATH if is_crypto_mode(date_str) else INSIGHTS_PATH
    if path.exists():
        insights = path.read_text(encoding="utf-8")
        base += (
            "\n\n---\n\n## 先週の反応分析からの改善方針（毎週日曜に更新。上のルールと食い違う場合は上のルールを優先）\n\n"
            + insights
        )
    return base


def is_verified(verify_log: str) -> bool:
    """検証ログにFAILまたは❌/⚠️があればFalse"""
    if "FAIL" in verify_log:
        return False
    lines = verify_log.split("\n")
    for line in lines:
        if re.search(r"^[\|\s]*[❌⚠️]", line):
            return False
    return True


# ──────────────────────────────────────────
# Opus 5.5 との壁打ち
# ──────────────────────────────────────────

CRITIC_MODEL = os.environ.get("CRITIC_MODEL", "claude-opus-5-5")
MAX_SPAR_ROUNDS = 2

CRITIQUE_PROMPT = """\
あなたは、FX・ゴールド・株価指数を扱うトレーダー「はじめ」さんのX投稿を、投稿前に一緒に磨く相談相手です。
はじめさんはFXのアフィリエイト収入で生計を立てていて、誤った情報や信用を落とす投稿は致命的です。
下書きを書いた担当者は、次の指示を受けて書いています。

<指示>
{rules}
</指示>

<下書き>
{draft}
</下書き>

X上のトレーダーと、FXをやったことがない人の両方の目線で、この下書きをより良くするための率直な指摘をしてください。見る観点:
- 【最優先】日本語として自然か。ルールに合わせたせいで不自然な言い回し・無理な言い換え・おかしな語尾になっていないか。なっていれば、自然な日本語に直す案を出す
- 当たり前すぎないか。FXを始めたばかりの人でも知っていることなら、テーマごと変える案を出す。「〜なのに」で始まる1行目は、本当に意外なことになっているか
- FXをやったことがない人が一度読んだだけで意味が分かるか。1行目で「え、なんで？」と引き込めるか。専門用語や、計算しないと分からない数字が残っていないか
- 事実の正確さと、誤解を招く書き方がないか。事実が怪しいと思ったらWebSearchで確認する
- 指示（テーマ・文体・人物像・締め方・禁止事項）に沿っているか
- 読んだ人が反応・保存・拡散したくなる中身と切り口になっているか
- 人が書いた自然な投稿に見えるか。いらない読点「、」で読みにくくなっていないか

直すべき点がなければ、1行目に OK とだけ書いて終える。
直すべき点があれば、1行目に「指摘あり」と書き、その下に指摘を重要な順に書く（なぜそう直すべきかも添える）。
改善案の文面を示す場合、新しい事実を足すなら、2つ以上のソースで確認できたものだけにし、確認したソースを添える。
価格や価格の水準は数字で書かない（キリのいい節目も含む）というルールがあるので、改善案にも価格の数字は入れない。
"""

REVISE_PROMPT = """\
{rules}

---

## 相談相手からの指摘を踏まえて書き直す

あなたが書いた下書き:
<下書き>
{draft}
</下書き>

相談相手（別のAI）からの指摘:
<指摘>
{critique}
</指摘>

日本語の自然さを最優先にして、指摘を1つずつ検討し、納得できるものは取り入れ、納得できないもの（上の指示に反する、事実が確認できない等）は取り入れずに書き直す。
指摘の中の新しい事実を使う場合は、自分でもWebSearchで2つ以上のソースから確認できたものだけを使う。
"""


def critique(rules: str, draft: str) -> str:
    prompt = CRITIQUE_PROMPT.format(rules=rules, draft=draft)
    try:
        return call_claude(prompt, timeout=600, model=CRITIC_MODEL)
    except (RuntimeError, subprocess.TimeoutExpired):
        print(f"::warning::{CRITIC_MODEL} を使えなかったため、既定のモデルで壁打ちしました")
        return call_claude(prompt, timeout=600)


def spar(rules: str, draft: str) -> str:
    for round_no in range(1, MAX_SPAR_ROUNDS + 1):
        print(f"\n[壁打ち {round_no}/{MAX_SPAR_ROUNDS}] {CRITIC_MODEL} に相談中...")
        feedback = critique(rules, draft)
        print(f"\n--- 指摘 ---\n{feedback}\n{'-'*40}")
        if feedback.strip().split("\n")[0].strip() == "OK":
            print("\n壁打ち完了（指摘なし）")
            return draft
        draft = draft_with_claude(REVISE_PROMPT.format(rules=rules, draft=draft, critique=feedback))
        print(f"\n--- 書き直し ({len(draft)}文字) ---\n{draft}\n{'-'*40}")
    return draft


# ──────────────────────────────────────────
# メインフロー
# ──────────────────────────────────────────

def generate_and_verify(date_str: str, slot: str) -> str:
    slot_label = SLOT_LABELS[slot]
    RUN_CONTEXT["slot"] = slot

    print(f"\n[STEP 1] 投稿生成中 ({slot_label})...")
    rules = build_generate_prompt(date_str, slot)
    draft = draft_with_claude(rules)
    print(f"\n--- 初回生成 ({len(draft)}文字) ---\n{draft}\n{'-'*40}")

    draft = spar(rules, draft)

    for attempt in range(1, MAX_VERIFY_ATTEMPTS + 1):
        print(f"\n[STEP 2] 検証中（{attempt}/{MAX_VERIFY_ATTEMPTS}回目）...")
        snap = market_snapshot() if is_crypto_mode(date_str) else ""
        market_data = f"\n## 取得済みの市場データ\n{snap}\n" if snap else ""
        if MARKET_FACTS_PATH.exists():
            market_data += ("\n## 確認済みの市場の前提（2つ以上の情報源で確認済み。これと一致する主張は ✅、食い違う主張は ❌ とする）\n"
                            + MARKET_FACTS_PATH.read_text(encoding="utf-8") + "\n")
        verify_log = call_claude(VERIFY_PROMPT.format(draft=draft, market_data=market_data))
        print(f"\n--- 検証ログ ---\n{verify_log}\n{'-'*40}")

        if is_verified(verify_log):
            print(f"\n✅ 検証パス（{attempt}回目で完了）")
            return draft

        print(f"\n⚠️ 検証で問題を検出（attempt {attempt}）")

        if attempt < MAX_VERIFY_ATTEMPTS:
            print(f"\n[STEP 3] 修正中...")
            draft = draft_with_claude(FIX_PROMPT.format(draft=draft, verify_log=verify_log))
            print(f"\n--- 修正後 ({len(draft)}文字) ---\n{draft}\n{'-'*40}")

    # 3回試して通らなかった
    print(f"\n❌ {MAX_VERIFY_ATTEMPTS}回の検証ループで問題が解消されませんでした", file=sys.stderr)
    print("投稿をブロックします。検証ログを確認してください:", file=sys.stderr)
    print(verify_log, file=sys.stderr)
    sys.exit(1)


def record_post(tweet_id: str, slot: str, text: str) -> None:
    with open(POSTED_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": tweet_id, "posted_at": datetime.now(JST).isoformat(timespec="seconds"),
                            "slot": slot, "text": text}, ensure_ascii=False) + "\n")


def post_to_x(text: str) -> str:
    client = tweepy.Client(
        consumer_key=os.environ["TWITTER_API_KEY"],
        consumer_secret=os.environ["TWITTER_API_SECRET"],
        access_token=os.environ["TWITTER_ACCESS_TOKEN"],
        access_token_secret=os.environ["TWITTER_ACCESS_TOKEN_SECRET"],
    )
    # X の手前の防御（Cloudflare）が一時的に止めた時は「Just a moment...」のHTMLが返る。
    # この時はXに届いておらず投稿もされていないので、少し待ってやり直す（二重投稿にはならない）
    waits = [60, 180, 300]
    for attempt in range(len(waits) + 1):
        try:
            response = client.create_tweet(text=text)
            return str(response.data["id"])
        except tweepy.errors.Unauthorized as e:
            resp_text = e.response.text if hasattr(e, "response") else str(e)
            print(f"401 Unauthorized: {resp_text}", file=sys.stderr)
            raise
        except tweepy.errors.Forbidden as e:
            resp_text = e.response.text if hasattr(e, "response") else str(e)
            blocked_at_edge = "<html" in resp_text[:500].lower() and "just a moment" in resp_text.lower()
            if blocked_at_edge and attempt < len(waits):
                print(f"403（Xの手前で一時的に止められた）。{waits[attempt]}秒待って再試行 {attempt + 1}/{len(waits)}", file=sys.stderr)
                time.sleep(waits[attempt])
                continue
            print(f"403 Forbidden: {resp_text[:1000]}", file=sys.stderr)
            raise


def main():
    slot = sys.argv[1] if len(sys.argv) > 1 else "morning"
    if slot not in SLOT_LABELS:
        print(f"ERROR: slot must be morning/noon/evening, got: {slot}", file=sys.stderr)
        sys.exit(1)

    date_str = datetime.now(JST).strftime("%Y-%m-%d")

    # 生成→検証→修正ループ（問題があれば自動でブロック）
    verified_text = generate_and_verify(date_str, slot)

    problems = find_problems(verified_text)
    if problems:
        print(f"❌ 投稿直前チェックNGのため中止: {problems}", file=sys.stderr)
        sys.exit(1)
    print(f"\n--- 投稿する本文 ---\n{verified_text}\n{'-'*40}")

    if not os.environ.get("TWITTER_API_KEY"):
        print("\nTWITTER_API_KEY未設定のため投稿をスキップ（ドライラン）")
        return

    post_at = os.environ.get("POST_AT")
    if post_at:
        wait = int(post_at) - time.time()
        target = datetime.fromtimestamp(int(post_at), JST).strftime("%H:%M")
        if wait > 0:
            print(f"\n{target} JST まで {int(wait)} 秒待ってから投稿します")
            time.sleep(wait)

    print("\n[STEP 4] X に投稿中...")
    tweet_id = post_to_x(verified_text)
    print(f"\n✅ 投稿完了: https://x.com/hajime_cp/status/{tweet_id}")
    record_post(tweet_id, slot, verified_text)


if __name__ == "__main__":
    main()
