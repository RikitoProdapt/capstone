# Screen design

_Japanese version below: [日本語](#japanese)_

We follow Google's design system **Material 3 Expressive** (m3.material.io, published 2025-05). We build the dark theme only.
Only the light gradient (energy) is taken from Google's new look (design.google "Designing Google for the AI Era").

## How colours are made

- We do not pick colour values by hand. Values generated with Google's official tool **Material Color Utilities** (npm `@material/material-color-utilities` 0.4.0, spec `2025`) go in `:root` of `src/styles.css`.
- Background, surfaces, text: `SchemeMonochrome` (source colour #4285F4, dark theme). Achromatic.
- Primary colour: primary / secondary-container / primary-container / tertiary of `SchemeVibrant` (source colour #4285F4, dark theme).
- Series colours: the primary of a `SchemeVibrant` built from each colour (#FF8A3D, #24C1E0) as the source colour.
- Status colours: error is the error of `SchemeMonochrome`. Warning (hue of #FBBC04) and success (hue of #34A853) take the same tones as error (colour 80, text on it 20, container 30, text on the container 90) from a TonalPalette.
- When colours change, regenerate them with the same tool.

## Where colour is used

Background, surfaces and text are achromatic. Colour is used for these four kinds only.

| Kind | Used on | Colour |
|---|---|---|
| Primary | Main actions (filled buttons), the selected navigation item, links, the stage in progress, the most important block on each screen (`.block.lead`, a surface lightly mixed with the primary colour), the next-step block (`.block.next`, a primary-colour surface) | Blue (Vibrant primary family) |
| Series | Only the two money series (over-charging and under-charging). Always shown with their names. Cause categories are told apart by name and get no colour (green, red, yellow or blue would be misread as status or primary colours). In the cause ranking, only the bar of the most likely candidate gets the primary colour | Orange, cyan |
| Status | Needs action (failed, rejected, error, new), warning (stale data, degraded AI answers), done (confirmed, reconciled, approved) | Red, yellow, green |
| AI | The Copilot panel (a surface lightly mixed with tertiary). Only while it is thinking, a light (energy) on the input border and the bottom edge of the screen. A light passes once over a new incident row | Pink (tertiary) and energy |

- Do not add a colour each time a new business distinction appears. There are many screens, so a colour means the same thing on every screen.
- energy follows "in tool products, show it only when the AI is helping" (design.google) and is not shown all the time.

## Surfaces

- The background is surface and the left navigation is surface-container (the pairing in m3.material.io "Color roles": surface for the body, surface-container for navigation).
- Content goes into a surface (container) per block. Do not place content directly on the background. This follows Expressive's "put content in groups and give the most important one the brightest surface".
- Normal blocks are surface-container-low, side panels are surface-container-high, and parts inside a surface (inputs, chips) are surface-container-highest.
- Do not stack the same surface inside itself.

## Type

- The typeface is Google Sans Flex, with system-ui if it cannot load. Numbers use tabular figures (tabular-nums).
- Headings use the emphasized styles (Expressive emphasized), which are the M3 styles (headline small 28/36, title medium 16/24) in bold. Numbers in the primary block are 36/44 bold.
- Text is on-surface, supporting text is on-surface-variant, and weaker text is outline. On a coloured surface, use the matching on- colour.

## Corners

Taken from the M3 corner scale: chips 8 (small), inputs and small surfaces 12 (medium), blocks 28 (extra large), buttons and the navigation selection full (full).

## Motion

Stop it under `prefers-reduced-motion`.

---

<a id="japanese"></a>

# 画面のデザイン

Google のデザインの決まり **Material 3 Expressive**(m3.material.io、2025-05 公開)に従う。暗い表示だけを作る。
光のグラデーション(energy)だけは、Google の新しい見た目(design.google「Designing Google for the AI Era」)から取る。

## 色の作り方

- 色の値は手で選ばない。Google の公式の道具 **Material Color Utilities**(npm `@material/material-color-utilities` 0.4.0、仕様 `2025`)で生成した値を `src/styles.css` の `:root` に置く。
- 地・面・文字: `SchemeMonochrome`(元の色 #4285F4、暗い表示)。無彩色。
- 主役の色: `SchemeVibrant`(元の色 #4285F4、暗い表示)の primary / secondary-container / primary-container / tertiary。
- 系列の色: 各色(#FF8A3D、#24C1E0)を元の色にした `SchemeVibrant` の primary。
- 状態の色: error は `SchemeMonochrome` の error。注意(warning、#FBBC04 の色相)と済み(success、#34A853 の色相)は、error と同じ段(色 80、上の文字 20、面 30、面の上の文字 90)を TonalPalette から取る。
- 色を変える時は、同じ道具で生成し直す。

## 色を付ける所

地・面・文字は無彩色。色を付けるのは次の4つだけ。

| 種類 | 何に | 色 |
|---|---|---|
| 主役 | 主な操作(塗りのボタン)、選択中の案内、リンク、進行中の段、各画面のいちばん大事なまとまり(`.block.lead`、主役の色を薄く混ぜた面)、次の一手のまとまり(`.block.next`、主役の色の面) | 青(Vibrant の primary 系) |
| 系列 | 金額の2系列(取りすぎ・取り漏れ)だけ。名前と必ず一緒に出す。原因の分類は名前で見分け、色は付けない(緑・赤・黄・青を当てると、状態の色や主役の色と読み違える)。原因の順位は、いちばん有力な候補の棒だけを主役の色にする | 橙・水色 |
| 状態 | 要対応(失敗、拒否、エラー、新規)・注意(古いデータ、AI の答えの劣化)・済み(確定、照合済み、承認済み) | 赤・黄・緑 |
| AI | Copilot の窓(tertiary を薄く混ぜた面)。考えている間だけ、入力欄の縁と画面の下端に光(energy)。新しいインシデントの行に一度だけ光が通る | 桃(tertiary)と energy |

- 業務の区別を増やすたびに色を増やさない。画面が多いので、色の意味は画面をまたいで同じにする。
- energy は「道具の製品では、AI が役立っている時にだけ出す」(design.google)に合わせ、常時は出さない。

## 面

- 地は surface、左の案内は surface-container(m3.material.io「Color roles」の、本体は surface・案内は surface-container の組)。
- 内容はまとまりごとに面(コンテナ)に入れる。地に直接内容を置かない。Expressive の「内容をまとまりに入れ、いちばん大事なものに最も明るい面を当てる」に従う。
- 普通のまとまりは surface-container-low、横の窓は surface-container-high、面の中の部品(入力、札)は surface-container-highest。
- 面の中に同じ面を重ねない。

## 字

- 書体は Google Sans Flex。読み込めない時は system-ui。数字は等幅の数字(tabular-nums)。
- 見出しは M3 の型(headline small 28/36、title medium 16/24)を太くした強調の型(Expressive の emphasized)。主役のまとまりの数字は 36/44 の太字。
- 文字は on-surface、補足は on-surface-variant、さらに弱いものは outline。色の面の上は、対になる on- の色。

## 角

M3 の角の段階から取る: 札 8(small)、入力・小さな面 12(medium)、まとまり 28(extra large)、ボタンと案内の選択 全丸(full)。

## 動き

`prefers-reduced-motion` の時は止める。
