# gakkun2

子ども（2026/10時点で小学4年生・学習障害あり）向けの学習強制アプリ。Windows 常駐（タスクトレイ）で、
一定間隔ごとに全画面・最前面の出題ウィンドウを出し、正解するまで閉じられない。正解するとお小遣いが加算される。

## 実行

```
pip install -r requirements.txt
python main.py                 # 起動（多重起動は黙って終了）
python main.py --list-monitors # モニタ一覧
python main.py --monitor 2     # 出題を表示するモニタを指定
python install_autostart.py    # スタートアップ登録（dist/Gakkun2.exe があればそちら）
```

テストコードは無い。ロジック確認は `quiz_app` を直接 import して検証し、
画面確認は `quiz_window.show_quiz()` を一時的な Tk ルートで呼んで `PIL.ImageGrab` でスクリーンショットを撮る。

## 構成

| ファイル | 役割 |
|---|---|
| `main.py` | 起動、引数処理、Tk ルート作成、トレイ・スケジューラ起動 |
| `quiz_app/scheduler.py` | 出題タイミング管理。正解後 `interval_minutes` で次の定期出題、誤答時は `retry_minutes` 後に同じ問題を再出題。スコア・お小遣いの保存、出金 |
| `quiz_app/questions.py` | 出題の選択。カテゴリ（掛け算/割り算/たし算・ひき算/漢字）を `category_weights`（1:1:1:2）の比率で選び、その中で重み付きランダム。漢字はレベル制 |
| `quiz_app/quiz_window.py` | 全画面の出題ウィンドウ。漢字は例文を表示し、対象語に下線 |
| `quiz_app/blocks.py` | 算数の答えた後（正解・誤答とも）に式を立方体ブロックのアニメーションで見せる（`show_blocks`）。正解時は描き終えて `block_view_seconds` 後に閉じる |
| `quiz_app/excel_data.py` | `kanji.xlsx` の読み込み（`KanjiEntry`） |
| `quiz_app/scores.py` | `scores.json` の読み書き。点数は -3〜5 にクランプ |
| `quiz_app/allowance.py` | `allowance.json`（獲得金額）の読み書き |
| `quiz_app/tray.py` | トレイメニュー（今すぐ出題・出金・終了[パスワード付き]） |
| `quiz_app/config.py` | `config.json` の読み込み。`DEFAULTS` にマージされるので新しい設定は `DEFAULTS` に追加する |
| `quiz_app/ime_control.py` | 漢字問題では IME をオン、算数ではオフにする |
| `quiz_app/speech.py` | 掛け算・割り算の答えた後に九九を SAPI（Haruka）で読み上げ（割り算も「除数 かける 商 は 被除数」、たし算・ひき算は「9 ひく 3 たす 5 は 11」）。`speak_math_answer` で切替。誤答時は読み終わってから wait.mp3 |
| `quiz_app/surara.py` | Chrome に `pause_tab_keyword`（「すらら」）を含むタブがあるかを MSAA（ctypes で IAccessible を直接呼ぶ。追加ライブラリなし）で調べる。1回1秒以上かかるので `TabWatcher` が別スレッドで `pause_check_seconds` ごとに確認 |
| `quiz_app/music.py`, `celebration.py` | 出題から `question_music_seconds`(10) 秒たって未回答なら `music/q.mp3`、放置時の音楽、正解時の効果音・紙吹雪。`wait.mp3`・`q.mp3` は放置時のランダム再生から除外 |

## データ

- `kanji.xlsx`（リポジトリ管理）: 先頭シート「問題」の列 `レベル | 例文 | 読み`。
  - 例文は読ませる語だけを全角 `［］` で囲み、それ以外はひらがな＋分かち書き（例: `がっこうには たくさんの ［人］が いる`）。
  - 読みは `［］` 内の語全体の読み（送り仮名込み）。複数正解は `/` 区切り。
  - レベル: 1=1年訓, 2=1年音・熟語, 3=2年訓, 4=2年音・熟語, … 8=4年音・熟語。熟語のレベルは含まれる最も高学年の漢字で決める。
- `scores.json`, `allowance.json`, `wait_state.json`, `gakkun2.log*`（git 管理外）: 実行時に作成。
  - スコアキー: `multiplication:a:b`, `division:除数:商`, `addsub:9-3+5`, `kanji:語:最初の読み`（読み問題）, `kanji_write:語:最初の読み`（書き取り問題）。例文を変えてもキーは変わらない。`kanji.xlsx` から消えた語のスコアは自動削除される。

## 出題ロジックの意図（変更時に壊さないこと）

- **さぼり対策**: 誤答・空欄エンター時は正解を表示し、その正解を入力するまで閉じられない（書き写し後も結果は不正解扱い）。`WM_DELETE_WINDOW` は無効化している。
  さらに誤答時は正解を表示したまま待ち時間の間は入力できず、その間 `music/wait.mp3` を流す（放置時のランダム再生からは除外）（すぐ誤答して答えを見る方が早く画面を閉じられる、というさぼりを防ぐ）。
  待ち時間は `wrong_wait_min_seconds`(10) 秒から始まり、誤答のたびに +`wrong_wait_step_seconds`(5) 秒、正解のたびに -5 秒（10〜`wrong_wait_max_seconds`(60) 秒）。`wait_state.json` に保存し再起動後も引き継ぐ。
- **同じ問題ばかり出る問題の対策**: 点数は -3 が下限。最低点の問題だけを出すのではなく重み付きランダム（苦手・未出題ほど出やすい）にし、直近5問は避ける。
- **やさしい順**: 漢字は易しいレベルから。現在レベルの問題の `level_up_ratio`(0.8) 以上が `mastery_score`(1) 点以上になると次のレベルが加わる。
- **書き取り**: `kanji.xlsx` の同じ行から自動生成（対象語を読みのカタカナで表示し、漢字で入力させる）。読み問題を `mastery_score` 点以上にした語だけ出す。交ぜ書きの語（目ひょう）は、ひらがな部分を同じ文字数以下の漢字にした書き方（目標）も正解にする（辞書が無いので読みまでは確かめない）。
- **たし算・ひき算（addsub）**: 3つの数を左から順に計算。各数は `addsub_min_number`〜`addsub_max_number`(1〜9)、途中の答えも最後の答えも 0〜`addsub_max_result`(20)。
- **ブロック表示**: 子どもは空間把握が得意なので、式の意味をブロックで見せる。掛け算 a×b は「a こずつ が b つぶん」で1列ずつ増やす。割り算は「除数こずつ取り出して列に並べる」（読み上げの「除数 かける 商」と同じ並び）。たし算・ひき算は1行ずつ増減を見せ、ひいたブロックは × で残す。5こ・10こごとに隙間を空ける。
- **「すらら」中は止める**: Chrome に「すらら」タブがある間は、定期出題も誤答リトライも出さずに待ち（音も出題ウィンドウからしか鳴らないので鳴らない）、タブが閉じたら出題する。起動直後は最初の確認が終わるまで止めておく。トレイの「今すぐ出題」は止めない。
  ただし「すらら」タブを開きっぱなしにして出題を避けるさぼりを防ぐため、タブが続けて `pause_max_minutes`(60) 分以上開いていたら止めずに通常どおり出題する（タブを閉じるとリセット）。
- 子ども向け表示文はひらがな多め・分かち書きにする。

## 注意

- Windows 専用（ctypes で imm32、pywin32、pystray）。
- 改行コードは CRLF 化の警告が出るが、既存どおりでよい。
