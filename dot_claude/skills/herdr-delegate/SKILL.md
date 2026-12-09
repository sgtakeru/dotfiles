---
name: herdr-delegate
description: herdr で依頼ごとにタブを作り、opus の Claude に実装を頼む。終わったら同じタブの別の pane で Codex に敵対的なレビューを頼み、指摘を直して push と PR の作成まで進めてからタブを閉じる。PR にレビューのコメントが付いたら、前回のセッションを新しいタブで再開して直す。利用者が /herdr-delegate と呼んだとき、または「herdr で別の claude に頼んで」「別のタブで並列に実装して」「PR のコメントに対応して」と頼んだときに使う。
---

# herdr-delegate

依頼ごとに herdr のタブを1つ作り、その中で実装（Claude、opus）とレビュー（Codex）を回す。この会話の Claude は依頼文を作り、進み具合を見て、判断が要る点を利用者に聞く役に回る。

- Codex のレビューの依頼の雛形: `prompts/codex-review.md`（このファイルと同じフォルダ）

## 親の会話を小さく保つ

この会話（親）では、呼び出しのたびに会話の全体を読み直す。親の会話が長く続くと、トークンの大半を親が使う。

- 依頼の状況は、会話ではなく状況のファイルに残す（次の節）。会話を消しても、そこから続けられるようにする。
- 依頼が1つ片付き（PR ができてタブを閉じた後など）、状況のファイルを書き終えたら、利用者に `/clear` を勧める。日が変わったときも勧める。
- 依頼の管理と関係のない調査（クラウドの資源の調査やログの読み込みなど）は、親でせずに別のセッションか、依頼として実装のタブに回す。
- 待つ間に `sleep` を挟んで `herdr agent read` で様子を見に行かない。「3. 完了を待つ」のとおり背景で待ち、終わってから1回だけ読む。読む行数も要る分に絞る。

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
- 状態: 実装中 | レビュー中 | 修正中 | PR 作成済み | コメント対応中
- PR: <URL>
- セッションの ID: <実装の Claude のセッションの ID>
- 決めたこと: <利用者が決めたことと、その理由>
- 次にすること: <待っていること、残っている作業>
```

- 段階が変わったら書き直す。書くのは、タブを作ったとき、利用者が判断したとき、PR ができたとき、PR のコメントへの対応を始めたときと終えたとき。
- 「決めたこと」には、会話で決まり、コミットや PR の説明文にまだ書かれていないことを書く。会話を消すと、ここにしか残らない。
- マージされて worktree を消したら、その節を消す。

## 0. 始める前に確かめる

- 状況のファイルがあれば読む。`herdr tab list`、`herdr agent list`、`git worktree list`、`gh pr list --author @me` と突き合わせ、ファイルと食い違う所（閉じたタブ、マージされた PR）を直す。
- `test "${HERDR_ENV:-}" = 1` が通ること。通らなければ、herdr の中で動いていないと伝えて止まる。
- herdr のコマンドの書き方は `herdr --skill` と `herdr <group>`（`herdr agent`、`herdr pane`、`herdr tab`）で確かめる。素の `herdr` は TUI を開くので実行しない。
- 依頼ごとに、短い名前（例: `issue123-fix`）とブランチの名前を決める。短い名前はタブの名前とエージェントの名前の両方に使う。エージェントの名前は `[a-z][a-z0-9_-]{0,31}` に合わせる。
- Bash のシェルは zsh なので、引用符で囲まない `$x` は単語に分かれない。`set -- $x` や `for x in "a b"` で値を分けて使うと、`--cwd` などに値がまるごと入る。タブや pane を作るコマンドには値を直に書く。作った後は `herdr pane get <pane> | jq -r .result.pane.cwd` で作業フォルダを確かめる。作業フォルダがホームのフォルダのまま Claude を起動したことがある。

## 1. worktree とタブを作る

同じリポジトリで2つ以上を並べるときは、依頼ごとに worktree を分ける。1つの作業ツリーを2つのエージェントが書き換えると、ブランチがぶつかる。

worktree を分けても、決まった一時フォルダを使うテストは、確認のコマンドを同時に流すとぶつかる（例: テストが `/tmp` の下の決まったフォルダに書き込む）。並べるときは、依頼文に「関係のないテストが落ちたら、そのテストを単独で流して通ることを確かめ、ほかの worktree の確認が終わってから流し直す」と書く。

worktree の置き場所は、先に worktrunk の設定（`~/.config/worktrunk/config.toml` の `worktree-path`。プロジェクトごとの `[projects."<ホスト>/<owner>/<repo>"]` を含む）を見て、そのとおりにする（`{{ repo_path }}/.worktrees/{{ branch | sanitize }}` なら、リポジトリの下の `.worktrees/<ブランチの / を - にしたもの>`）。設定がなければ `../<リポジトリ>.<ブランチの / を - にしたもの>` にする。

```bash
git fetch -q origin
git worktree add -q -b <ブランチ> <worktree の置き場所> origin/main
herdr tab create --workspace "$HERDR_WORKSPACE_ID" --cwd <worktree の絶対パス> --label <短い名前> --no-focus
```

`tab create` の結果の `.result.root_pane.pane_id` が実装の pane になる。タブを作ったら、状況のファイルに依頼の節を足す。

普段はタブを使う。元のタブを分けると幅が半分（128 桁なら 64 桁）になり、Claude の画面が読みにくい。1つの依頼に、実装とレビューの2つの pane も要る。元のタブに pane で開くのは、依頼が1件だけですぐ終わり、横で見ていたいときか、画面が広いときだけにする。

## 2. 依頼文を haiku で直して、opus に送る

1. Claude が依頼文の下書きを書く。下書きには次のことを入れる。
   - 何をするか、計画書や手本（コミット、PR の番号）のある場所
   - 確認のコマンド（`just check` など）と、計画書にある確認の項目（`docker build`、旧新の比較など）を省かずに実行すること
   - コミットメッセージを yomiyasu の全手順（検査も含む）で推敲すること。帰属表示を付けないこと
   - push と PR の作成をせずに、コミットまで終えたら報告して止まること。報告には変えたこと、実行した確認とその結果、未決の点を入れる
   - 計画書で決まっていない動作の変更は、自分で決めずに質問すること
   - worktree のパスが変わると、プロジェクトのメモリは読み込まれない。コミットや PR の決まりなど、メモリにある約束は依頼文に書く
2. 下書きを Agent（`model: haiku`）に渡して直させる。残すことを指定し、ツールを使わずに本文だけを返させる。依頼ごとに違う所はプレースホルダーにしておき、直した後で埋める。
3. 実装の Claude を opus で起動し、直した依頼文を送る。

```bash
herdr agent start <短い名前> --kind claude --pane <実装の pane> --timeout 60000 -- --model opus
herdr agent prompt <短い名前> "<依頼文>"
```

「依頼のプロンプトは haiku で」は依頼文を haiku で直すという意味で、haiku で実装させる意味ではない。取り違えて haiku に実装させ、作り直したことがある。

依頼文、haiku に直させる下書き、Codex への依頼は AI への指示なので、yomiyasu を通さない。yomiyasu を使うのは、コミットメッセージと、PR・Issue のタイトル・説明文・コメント（返信）を作るときだけにする。

## 3. 完了を待つ

エージェントごとに、別々の背景のコマンドで待つ。1つのコマンドで順に待つと、先に終わったほうの次の段階が遅れる。

```bash
herdr agent wait <短い名前> --timeout 7200000 | jq -r '.result.agent.agent_status // .error.message'
```

- `done`・`idle` なら、`herdr agent read <名前> --source recent-unwrapped --lines 100` で報告を読み、`git log origin/main..HEAD` でコミットを確かめる。
- `blocked` なら、質問か確認のダイアログで止まっている。動いている間は `--lines` の読み取りが断られるので、`--source visible` で読む。勝手に答えず、利用者に聞く（AskUserQuestion）。
- 質問のダイアログに複数のタブがあるときは、`send-keys` の `right`・`left` で移って全部を読む。答えるときは、今どのタブにいるかを `--source visible` で確かめてから `enter` を送る。いるタブを取り違えると、1つにしか答えが入らない。文で答えを送っても、ダイアログが開いていれば入力の待ちに積まれるだけなので、ダイアログで選ぶ。
- pane を別のタブへ移すと `herdr agent wait` は切れる。移した後は待ち直す。

## 4. Codex にレビューを頼む

コミットが済んだら、同じタブで実装の pane の下に Codex を起動する。

```bash
P=$(herdr pane split --pane <実装の pane> --direction down --cwd <worktree> --no-focus | jq -r .result.pane.pane_id)
herdr agent start <短い名前>-review --kind codex --pane "$P" --timeout 60000
herdr agent prompt <短い名前>-review "<レビューの依頼文>"
```

依頼文は `prompts/codex-review.md` を使う。プレースホルダーを依頼に合わせて埋める。雛形は haiku で直したもので、次の2つの意図が入っている。雛形を書き換えるときもこの2つは残す。

- 敵対的にレビューする（作者の説明やコメントを信じず、壊れる入力や状態を探す）
- 実際には起こりえないパターンの指摘は要らない（指摘するなら、それが実際に起きる経路を示す）

終わったら、`herdr agent read <短い名前>-review --source recent-unwrapped --lines 150` の最後のほうから指摘を読む。

## 5. 指摘と未決の点を利用者に聞き、直させる

- 指摘ごとに、直すか、直さずに計画書などに書くかを決める。実装の報告にあった未決の点と一緒に、AskUserQuestion で聞く。勧める案を1つ目に置く。
- 決まったことを実装の Claude に送り、直してから push と PR の作成まで進めさせる。PR については次を伝える。
  - 既存の PR の形に合わせる（手本の PR の番号を書く）
  - 変更内容には指摘で直したことも含め、Codex などの内部レビューの節は書かない
  - タイトルと説明文は yomiyasu で推敲し、帰属表示は付けない
  - リポジトリの PR のタイトルの決まり（読点を付けないなど）があれば書く
  - 確認のコマンドを通してから push する
  - 終わったら PR の URL を報告して止まる

## 6. 片付ける

PR ができたら（指摘を直して push した後）、タブを閉じる。マージまで開けておかない。レビューを待つ間のタブがたまると、今動いている数が分からなくなる。

閉じる前に、実装の Claude のセッションの ID を控える。worktree のパスの `/` と `.` を `-` にしたフォルダが `~/.claude/projects/` の下にあり、その中で一番新しい `.jsonl` の名前が ID になる。

```bash
command ls -t ~/.claude/projects/$(echo <worktree の絶対パス> | sed 's#[/.]#-#g')/*.jsonl | head -1
herdr tab close <タブの ID>
```

worktree は、PR に直しが入るときのために残す。マージの後に `git worktree remove` で消す。

最後に、PR の URL、CI の状態、決めた未決の点、セッションの ID を状況のファイルに書き、利用者に伝える。ほかに動いている依頼がなければ、`/clear` を勧める。

## 7. PR にレビューのコメントが付いたら

1. `gh api repos/<owner>/<repo>/pulls/<番号>/comments`（行へのコメント）、`.../pulls/<番号>/reviews`、`.../issues/<番号>/comments` でコメントを読む。
2. PR ごとに新しいタブを作り（名前は `pr<番号>-fix` など）、作業フォルダが worktree になったことを確かめてから、控えたセッション（状況のファイルの「セッションの ID」）を opus で再開する。前回の文脈が残っているので、計画書や経緯を書き直さずに済む。

```bash
herdr agent start <名前> --kind claude --pane <pane> --timeout 60000 -- --resume <セッションの ID> --model opus
```

3. 依頼文にはコメントの本文と場所を書き、次を頼む。
   - 指摘がコードと合っているかを先に確かめる。合っていなければ直さずに報告する
   - 直したら確認のコマンドを通し、yomiyasu で推敲したコミットメッセージで commit して push する。帰属表示は付けない
   - 返信の案を yomiyasu で推敲して書く（前置きを付けずに本題から）。GitHub には投稿しない
   - 変えたこと、確認の結果、push したコミット、返信の案を報告して止まる
4. 直しが小さい（コメントや依存の下限など）なら Codex のレビューは省いてよい。動作を変える直しなら、「4. Codex にレビューを頼む」の手順で頼む。
5. 返信を投稿するかは利用者に聞く。push が済んだらタブを閉じる。
