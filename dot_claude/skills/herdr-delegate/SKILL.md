---
name: herdr-delegate
description: herdr で依頼ごとにタブを作り、別の Claude に実装から検証、push、PR の作成まで任せる。PR に付いたレビューのコメントへの対応も任せる。利用者が /herdr-delegate と呼んだとき、または「herdr で別の claude に頼んで」「別のタブで並列に実装して」「PR のコメントに対応して」と頼んだときに使う。
---

# herdr-delegate

依頼ごとに herdr のタブを1つ作る。この会話（親）は依頼の起動、状態の通知、完了の確認と片付けを担当する。依頼先の Claude（opus）が必要に応じて同じタブで Codex に実装前の設計レビューと実装後の検証を頼み、修正から push まで進める。

## 質問は依頼先のタブで扱う

- 仕様の相談、実行の承認、レビュー中の質問には、利用者がその質問を出した pane で直接答える。`wait-agent.sh` が herdr の通知で回答先だけを知らせる（例: `issue123-fix` は Claude、`issue123-fix-review` は同じタブの Codex）。フォーカスは変えない。
- 親は質問や回答を読み取らず、AskUserQuestion で聞き直したり、キーやプロンプトで代理回答したりしない。利用者が親で回答した場合も、該当の pane を案内する。
- 設計レビューの結果、実装の検証結果、Codex の指摘と修正のやり取り、判断の経緯は依頼先のセッションに残す。親には完了時の要約だけを返す。

## 親の会話を小さく保つ

- 依頼の状況は、会話ではなく状況のファイルに残す（次の節）。会話を消しても、そこから続けられるようにする。
- すべての依頼が片付き（PR ができてタブを閉じた後など）、状況のファイルを書き終えたら、利用者に `/clear` を勧める。
- 依頼の管理と関係のない調査（クラウドの資源の調査やログの読み込みなど）は、親でせずに別のセッションか、依頼として実装のタブに回す。
- 待つ間に `sleep` を挟んで `herdr agent read` で様子を見に行かない。「3. 完了を待つ」のとおり背景で待つ。

## 状況のファイル

状況のファイルは、元のリポジトリの git のフォルダに置く（コミットされず、worktree からも同じ場所を指す）。

```bash
F=$(git rev-parse --path-format=absolute --git-common-dir)/herdr-delegate.md
```

依頼ごとに1つの節を書く。

```markdown
## <短い名前>
- ブランチ: <ブランチ>
- worktree: <worktree の絶対パス>
- タブ ID / 実装の pane ID: <タブ ID> / <pane ID>
- 状態: 作業中 | 要確認 | PR 作成済み | コメント対応中
- 完了報告: <今回の報告用ファイルの絶対パス>
- PR: <URL>
- セッションの ID: <実装の Claude のセッションの ID>
- 次にすること: <待機の再開、PR の確認など>
```

- タブを作ったとき、要確認になったとき、PR ができたとき、コメント対応の開始時と終了時に該当の節だけを更新する。質問、回答、判断の理由は転記しない。
- マージされて worktree を消したら、その節を消す。

## 0. 始める前に確かめる

- `test "${HERDR_ENV:-}" = 1` が通ること。通らなければ、herdr の中で動いていないと伝えて止まる。
- 状況のファイルがあれば、`herdr agent list | jq -r '.result.agents[] | [.tab_id,.pane_id,.agent_status] | @tsv'`、`git worktree list`、`gh pr list --author @me --json number,headRefName` と突き合わせ、閉じたタブやマージされた PR の記録を直す。
- herdr のコマンドの書き方が不明なときは、該当の `herdr <group> <command> --help` や `herdr --skill` の必要な箇所を確認する。素の `herdr` は TUI を開くので実行しない。
- 依頼ごとに、短い名前（例: `issue123-fix`）とブランチの名前を決める。短い名前はタブの名前とエージェントの名前の両方に使う。`-review` を付けても32文字以内になるように、短い名前は `[a-z][a-z0-9_-]{0,24}` に合わせる。
- Bash のシェルは zsh なので、引用符で囲まない `$x` は単語に分かれない。`set -- $x` や `for x in "a b"` で値を分けて使うと、`--cwd` などに値がまるごと入る。タブや pane を作るコマンドには値を直に書く。作った後は `herdr pane get <pane> | jq -r .result.pane.cwd` で作業フォルダを確かめ、対象の worktree でなければ Claude を起動しない。ホームのフォルダのままだと、依頼先の Claude が対象のリポジトリの外で動く。

## 1. worktree とタブを作る

同じリポジトリで2つ以上を並べるときは、依頼ごとに worktree を分ける。1つの作業ツリーを2つのエージェントが書き換えると、ブランチがぶつかる。

worktree を分けても、決まった一時フォルダを使うテストは、確認のコマンドを同時に流すとぶつかる（例: テストが `/tmp` の下の決まったフォルダに書き込む）。並べるときは、依頼文に「関係のないテストが落ちたら、そのテストを単独で流して通ることを確かめ、ほかの worktree の確認が終わってから流し直す」と書く。

worktree の置き場所は、先に worktrunk の設定（`~/.config/worktrunk/config.toml` の `worktree-path`。プロジェクトごとの `[projects."<ホスト>/<owner>/<repo>"]` を含む）を見て、そのとおりにする（`{{ repo_path }}/.worktrees/{{ branch | sanitize }}` なら、リポジトリの下の `.worktrees/<ブランチの / を - にしたもの>`）。設定がなければ `../<リポジトリ>.<ブランチの / を - にしたもの>` にする。 `--no-track` を付け、ブランチの上流を `origin/main` にしない（`push.default` が `tracking` だと、push が `main` に向かう）。最初の push は `git push -u origin <ブランチ>` で行う。

```bash
git fetch -q origin
git worktree add -q --no-track -b <ブランチ> <worktree の置き場所> origin/main
herdr tab create --workspace "$HERDR_WORKSPACE_ID" --cwd <worktree の絶対パス> --label <短い名前> --no-focus
```

`tab create` の結果の `.result.root_pane.pane_id` が実装の pane になる。タブを作ったら、状況のファイルに依頼の節を足す。

## 2. 依頼文を haiku で直して、opus に送る

1. Claude が依頼文の下書きを書く。下書きには次のことを入れる。
   - 何をするか、計画書や手本（コミット、PR の番号）のある場所
   - 確認のコマンド（`just check` など）と計画書の検証項目（`docker build`、旧新の比較など）
   - PR の手本とタイトルの決まり。利用者からレビューの指定があればその内容
   - 仕様の判断は依頼先の pane で利用者に聞き、決めたことと理由をそのセッションに残すこと
   - コミットや PR の決まりのうち、この依頼で必ず守ること（プロジェクトのメモリは worktree でも読み込まれるので、全部は書き写さない）
2. 下書きを Agent（`model: haiku`）に渡して直させる。残すことを指定し、ツールを使わずに本文だけを返させる。依頼ごとに違う所はプレースホルダーにしておき、直した後で埋める。
3. 起動ごとに空の完了報告用ファイルを作り、絶対パスを状況のファイルに控える。直した依頼文の末尾に「`<D の絶対パス>/prompts/implementation.md` を読んで、新規実装の手順で PR 作成まで進めてください。短い名前は <名前>、完了報告の保存先は <REPORT の絶対パス> です」と追記する。親は手順やレビューの雛形を展開しない。

```bash
D="$HOME/.claude/skills/herdr-delegate"
REPORT=$(mktemp -t herdr-result)
herdr agent start <短い名前> --kind claude --pane <実装の pane> --timeout 60000 -- --model opus
```

実装は opus に頼む。AI への指示は yomiyasu に通さない。

## 3. 完了を待つ

次のコマンドを依頼ごとに別々の背景のコマンドとして実行する。Bash の呼び出しを分けるときは変数を実際の値に置き換える。

```bash
bash "$D/wait-agent.sh" <短い名前> --prompt "$(cat <<'PROMPT'
<依頼文>
PROMPT
)"
```

- `blocked` の間はスクリプトが通知して回答後の状態変化を待つ。親の会話にダイアログを取り込まない。起動時の `agent_not_ready` もその pane で利用者に対応してもらい、入力可能になってから初回の依頼を送る。
- `done`・`idle` でも、今回の完了報告が空ならタブを閉じない。通常の文章での質問や中断の可能性がある。タブ名と担当だけを知らせ、`bash "$D/wait-agent.sh" <短い名前> --after-input` で次の作業開始から待つ。待ち始める前に完了していないか報告を再確認する。
- タイムアウト、pane の移動、親の再開時は、報告の有無と `herdr agent get <名前> | jq -r .result.agent.agent_status` を確認する。作業中やダイアログ表示中なら `bash "$D/wait-agent.sh" <名前>` で待ち直す。依頼を重複送信しない。
- 今回の報告があればその要約だけを読む。Claude が `done`・`idle` であることを確認し、報告の HEAD と、対象の worktree の `git rev-parse HEAD`、`gh pr view <番号> --json url,headRefOid` を照合する。不一致や未解決事項があれば要確認としてタブを残す。

## 4. 片付ける

完了を確認したらタブを閉じる。マージまで開けておかない。

閉じる前に、実装の Claude のセッションの ID を控える。worktree のパスの `/` と `.` を `-` にしたフォルダが `~/.claude/projects/` の下にあり、その中で一番新しい `.jsonl` の名前が ID になる。

```bash
command ls -t ~/.claude/projects/$(echo <worktree の絶対パス> | sed 's#[/.]#-#g')/*.jsonl | head -1
herdr tab close <タブの ID>
```

worktree は、PR に直しが入るときのために残す。マージの後に `git worktree remove` で消す。

PR の URL、CI の状態、セッションの ID を状況のファイルに書き、利用者に伝える。Codex が見つけた回帰と再検証の結果があれば一言添える。今回の完了報告用ファイルとその記録は片付ける。ほかに動いている依頼がなければ、`/clear` を勧める。

## 5. PR にレビューのコメントが付いたら

1. PR ごとに新しいタブを作り（名前は `pr<番号>-fix` など）、作業フォルダが worktree になったことを確かめる。手順2と同様に新しい完了報告用ファイルを作る。タブと pane の ID、報告の保存先を更新する。
2. 控えた実装のセッションを opus で再開する。

```bash
herdr agent start <名前> --kind claude --pane <pane> --timeout 60000 -- --resume <セッションの ID> --model opus
```

3. 手順3で「`<D の絶対パス>/prompts/implementation.md` を読み、PR <URL> のコメント対応を進めてください。短い名前は <名前>、今回の完了報告の保存先は <REPORT の絶対パス> です」と送る。利用者の指定があれば添える。親はコメントや返信案を読み込まない。
4. 手順3、4に従って push と対応結果を確認して片付ける。
