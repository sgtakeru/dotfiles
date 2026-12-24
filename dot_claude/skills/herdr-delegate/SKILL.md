---
name: herdr-delegate
description: herdr で依頼ごとにタブを作り、別の Claude に実装から検証、push、PR の作成まで任せる。PR に付いたレビューのコメントへの対応も任せる。利用者が /herdr-delegate と呼んだとき、または「herdr で別の claude に頼んで」「別のタブで並列に実装して」「PR のコメントに対応して」と頼んだときに使う。
---

# herdr-delegate

依頼ごとに herdr のタブを1つ作る。この会話（親、CoS）は依頼の起動、状況の把握、完了の確認と片付けを担当する。親はどのフォルダで動いていてもよく、複数のリポジトリの依頼をまとめて扱う。依頼先の Claude（opus）が必要に応じて同じタブで Codex に実装前の設計レビューと実装後の検証を頼み、修正から push まで進める。

## 質問は依頼先のタブで扱う

- 仕様の相談、実行の承認、レビュー中の質問には、利用者がその質問を出した pane で直接答える。依頼先が `needs` に書いた時点で `sewa` が herdr の通知を出す（Codex の pane の分は `wait-agent.sh` が出す）。フォーカスは変えない。
- 親は質問や回答を読み取らず、AskUserQuestion で聞き直したり、キーやプロンプトで代理回答したりしない。利用者が親で回答した場合も、該当の pane を案内する。
- 設計レビューの結果、実装の検証結果、Codex の指摘と修正のやり取り、判断の経緯は依頼先のセッションに残す。親には完了時の要約だけを返す。

## 親の会話を小さく保つ

- 状況の正は、会話ではなく `sewa` に置く。会話を消しても、そこから続けられる。
- すべての依頼が片付いたら、利用者に `/clear` を勧める。
- 依頼の管理と関係のない調査は、親でせずに、別のセッションか依頼として実装のタブに回す。
- 待つ間に `herdr agent read` で様子を見に行かない。利用者が依頼先と直接話している間は手を引き、中継も確認もしない。

## 状況の管理

`sewa`（実体は `bin/sewa`、データは `~/cos/status.db`）だけで読み書きする。前の名前の `cos-status` でも同じものが動く。DB を直接触らない。項目は `sewa --help` に出る。

| 使う場面 | コマンド |
|---|---|
| 依頼を作る | `sewa new <短い名前> path=<元のリポジトリ> branch=… worktree=… tab=… pane=…` |
| 状況を聞かれたとき、会話の始め | `sewa list`（GitHub・herdr と突き合わせ、`YOU` を先頭に、食い違いを `flags` に出す） |
| 利用者が一覧を開いたままにする | `sewa`（`sewa status` も同じ。herdr のタブで実行するか、`prefix+shift+s` でポップアップに出す。依頼の記録は書き換えず、自動で更新する。`↑↓`・`j`/`k` で選び、`Space` で詳細、`Enter` でその pane に移り、`Tab` で次のカテゴリーに移る。`q` か `Esc` で終わる。`d` か `--dopa` で派手な見た目になる。Claude と Codex の使用量も出る。Claude の分は `~/.claude/statusline.sh` が `~/cos/usage/` に控えた値） |
| 前回からの変化を見る | `sewa changes` |
| 1件の詳細 | `sewa get <短い名前>` |
| 終わった、または止まっている依頼を続ける | `sewa resume <短い名前> tab=… pane=…` |

- GitHub には、`gh` にログイン済みのアカウントから、リポジトリごとに見えるものを自動で選んで問い合わせる。使用中のアカウントは変えないので、`gh auth switch` は要らない。
- `state` は `working`、`waiting`（`needs` が必須）、`review`（PR ができて手を離れた）、`hold`（保留）、`closed`（片付けた）。
- `needs` は次に動く人と内容。利用者なら `you: <やること>`、ほかの人なら `<名前>: <内容>`、CI や Codex なら `ci: <内容>`・`codex: <内容>`。
- `state`・`needs`・`prs`・`result` は依頼先が、`ask`・`ci`・`codex`・`back`・`pr`・`done` で書く（`prompts/implementation.md`）。依頼は `HERDR_PANE_ID` と記録した `pane` の一致で決まるので、`pane` を正しく保つ。親が書くのは、作成、tab・pane・session、保留、`closed` だけにする。
- 利用者に状況を伝えるときは、記憶や推測ではなく、直前の `sewa list` の内容で答える。利用者の対応が要るものは `YOU: <やること>` と pane を示す。質問の中身は聞き直さない。
- 依頼先に声をかけるのは、`flags` に食い違いや対応の要ること（agent の停止、CI の失敗、コンフリクト、未解決のコメントなど）が出たときだけにする。
- ほかの作業でも使う長い成果物は `~/cos/notes/` に置き、`note` にパスを書く。

## 0. 始める前に確かめる

- `test "${HERDR_ENV:-}" = 1` が通ること。通らなければ、herdr の中で動いていないと伝えて止まる。
- `sewa list` を見て、`flags` に出た食い違いを先に片付ける。
- herdr のコマンドの書き方が不明なときは、該当の `herdr <group> <command> --help` や `herdr --skill` の必要な箇所を確認する。素の `herdr` は TUI を開くので実行しない。
- 依頼ごとに、短い名前（例: `issue123-fix`）とブランチの名前を決める。短い名前はタブ、エージェント、`sewa` のすべてで同じものを使う。`-review` を付けても32文字以内になるように、短い名前は `[a-z][a-z0-9_-]{0,24}` に合わせる。
- Bash のシェルは zsh なので、引用符で囲まない `$x` は単語に分かれない。`set -- $x` や `for x in "a b"` で値を分けて使うと、`--cwd` などに値がまるごと入る。タブや pane を作るコマンドには値を直に書く。作った後は `herdr pane get <pane> | jq -r .result.pane.cwd` で作業フォルダを確かめ、対象の worktree でなければ Claude を起動しない。ホームのフォルダのままだと、依頼先の Claude が対象のリポジトリの外で動く。

## 1. worktree とタブを作る

同じリポジトリで2つ以上を並べるときは、依頼ごとに worktree を分ける。1つの作業ツリーを2つのエージェントが書き換えると、ブランチがぶつかる。

worktree を分けても、決まった一時フォルダを使うテストは、確認のコマンドを同時に流すとぶつかる（例: テストが `/tmp` の下の決まったフォルダに書き込む）。並べるときは、依頼文に「関係のないテストが落ちたら、そのテストを単独で流して通ることを確かめ、ほかの worktree の確認が終わってから流し直す」と書く。

worktree の置き場所は、先に worktrunk の設定（`~/.config/worktrunk/config.toml` の `worktree-path`。プロジェクトごとの `[projects."<ホスト>/<owner>/<repo>"]` を含む）を見て、そのとおりにする（`{{ repo_path }}/.worktrees/{{ branch | sanitize }}` なら、リポジトリの下の `.worktrees/<ブランチの / を - にしたもの>`）。設定がなければ `../<リポジトリ>.<ブランチの / を - にしたもの>` にする。 `--no-track` を付け、ブランチの上流を `origin/main` にしない（`push.default` が `tracking` だと、push が `main` に向かう）。最初の push は `git push -u origin <ブランチ>` で行う。

```bash
cd <元のリポジトリの絶対パス>
git fetch -q origin
git worktree add -q --no-track -b <ブランチ> <worktree の置き場所> origin/main
herdr workspace list | jq -r '.result.workspaces[] | select(.label == "<リポジトリ名>") | .workspace_id'
```

タブは、CoS の workspace ではなく、依頼先のリポジトリの workspace に開く。workspace の名前は、owner を除いたリポジトリ名にする（例: `example-app`）。フォーカスは動かさない。

```bash
# workspace があるとき
herdr tab create --workspace <workspace の ID> --cwd <worktree の絶対パス> --label <短い名前> --no-focus
# ないとき。一緒にできる最初のタブを依頼のタブとして使う
herdr workspace create --cwd <worktree の絶対パス> --label <リポジトリ名> --no-focus
herdr tab rename <.result.tab.tab_id> <短い名前>
```

同じ名前の workspace が2つ以上出たら、中の pane の作業フォルダを見て、依頼先のリポジトリのものを選ぶ。

`tab create` と `workspace create` のどちらも、結果の `.result.root_pane.pane_id` が実装の pane になる。タブを作ったら `sewa new` で依頼を作る。

## 2. 依頼文を haiku で直して、opus に送る

1. Claude が依頼文の下書きを書く。下書きには次のことを入れる。
   - 何をするか、計画書や手本（コミット、PR の番号）のある場所
   - 確認のコマンド（`just check` など）と計画書の検証項目（`docker build`、旧新の比較など）
   - PR の手本とタイトルの決まり。利用者からレビューの指定があればその内容
   - 仕様の判断は依頼先の pane で利用者に聞き、決めたことと理由をそのセッションに残すこと
   - コミットや PR の決まりのうち、この依頼で必ず守ること（プロジェクトのメモリは worktree でも読み込まれるので、全部は書き写さない）
2. 下書きを Agent（`model: haiku`）に渡して直させる。残すことを指定し、ツールを使わずに本文だけを返させる。依頼ごとに違う所はプレースホルダーにしておき、直した後で埋める。
3. 直した依頼文の末尾に「`<D の絶対パス>/prompts/implementation.md` を読んで、新規実装の手順で PR 作成まで進めてください。短い名前は <名前> です」と追記する。親は手順やレビューの雛形を展開しない。

```bash
D="$HOME/.claude/skills/herdr-delegate"
herdr agent start <短い名前> --kind claude --pane <実装の pane> --timeout 60000 -- --model opus
```

実装は opus に頼む。AI への指示は yomiyasu に通さない。

## 3. 完了を待つ

依頼文を送り、依頼ごとに別々の背景のコマンドとして `sewa wait` を実行する。

```bash
herdr agent prompt <短い名前> "$(cat <<'PROMPT'
<依頼文>
PROMPT
)" >/dev/null
sewa wait <短い名前>   # 背景で実行する
```

- 起動時の `agent_not_ready` や `agent_blocked` は、その pane で利用者に対応してもらい、入力可能になってから送る。依頼を重複して送らない。
- 依頼先がターンを終えただけでは戻らない。`wake` の値で次を決める。
  - `review`: `result` と `prs` を読む。`sewa list` で PR の CI とコンフリクトを確かめ、worktree の `git status -sb` に未コミットや未 push がないことを確かめて「4. 片付ける」に進む。食い違いがあればタブを残す。
  - `hold`・`closed`: 理由を `sewa get` で確かめる。
  - `stalled`: 理由を書かずに止まっている。`herdr agent read <短い名前> --source recent-unwrapped --lines 40` で一度だけ理由を確かめ、利用者への質問なら pane を案内し、書き忘れなら依頼先に `sewa` の更新を頼む。
  - `agent-missing`: タブが閉じられたか移動した。`herdr agent list` で探し、pane を直す。
  - `timeout`: そのまま待ち直す。利用者には報告しない。
- 利用者の回答待ちの間は戻らない。通知は利用者に直接届いているので、親から重ねて知らせない。

## 4. 片付ける

完了を確認したらタブを閉じる。マージまで開けておかない。

閉じる前に、実装の Claude のセッションの ID を `sewa set <短い名前> session=<ID> tab= pane=` で控える。worktree のパスの `/` と `.` を `-` にしたフォルダが `~/.claude/projects/` の下にあり、その中で一番新しい `.jsonl` の名前が ID になる。

```bash
command ls -t ~/.claude/projects/$(echo <worktree の絶対パス> | sed 's#[/.]#-#g')/*.jsonl | head -1
herdr tab close <タブの ID>
```

worktree は、PR に直しが入るときのために残す。`list` にすべてマージ済みと出たら、内容が main に入ったことを確かめて `git worktree remove` で消し、ローカルのブランチも消して `state=closed` にする。

利用者に PR の URL と CI の状態を伝える。Codex が見つけた回帰と再検証の結果があれば一言添える。ほかに動いている依頼がなければ、`/clear` を勧める。

## 5. PR にレビューのコメントが付いたら

1. PR ごとに、手順1と同じくリポジトリの workspace に新しいタブを作り（名前は短い名前と同じ）、作業フォルダが worktree になったことを確かめる。`sewa resume <短い名前> tab=… pane=…` で作業中に戻す。エージェントの名前は、前と同じ短い名前にする。
2. 控えた実装のセッションを opus で再開する。

```bash
herdr agent start <名前> --kind claude --pane <pane> --timeout 60000 -- --resume <セッションの ID> --model opus
```

3. 手順3で「`<D の絶対パス>/prompts/implementation.md` を読み、PR <URL> のコメント対応を進めてください。短い名前は <名前> です」と送る。利用者の指定があれば添える。親はコメントや返信案を読み込まない。
4. 手順3、4に従って push と対応結果を確認して片付ける。
