# Publication scan

`tools/publication/scan.py` lists what a repository, its wiki drafts or a site would show the public that it should not. It is an instrument: it lists, with file and line, and judges nothing; whoever prepares the launch decides each finding. It reads only, changes nothing, and fetches nothing: its git commands run with lazy fetching off, so a partial clone whose history lacks an object is reported unreadable (exit 2) rather than completed from its remote.

```sh
python -I -B tools/publication/scan.py [--names FILE] [--machine] [--private-repo NAME] [--json FILE] ROOT...
```

It exits 0 when nothing is found, 1 when something is, and 2 when a root or the names file cannot be read (it then prints `publication: unreadable: <what>` on standard error).

## What it reads

A root that is a git work tree is read as it would be published: the files `git ls-files` lists (an untracked file is never published, so it is not read, and a link to it is broken), the message, author and committer of every commit reachable from any ref, read from the raw commit objects, the name, message and tagger of every annotated tag, read from the raw tag objects, every earlier version of a file that any ref reaches and the scan did not read in the work tree (a secret deleted from the tree, or committed and then edited without a commit, stays in the history and is published with it), and every path any ref's trees hold that the tree does not hold now (a private name in a file or folder name stays in the history after a rename). Each object is read as its own type, so a tag is never read as a tree or a file. A ref name is read only from `--refs FILE`: the output of `git ls-remote` for the remote that will publish (or one name per line), so every branch, tag and pull request name the public will see is checked like a path; the scan itself still contacts nothing, and an empty listing is unreadable (exit 2). Any other root is read whole, outside `.git`, `node_modules`, virtual environments, caches, `build` and `dist`. A symbolic link is read as the path it holds, which is what git stores and publishes; it is never followed, so nothing outside the root is read. A file with a NUL byte in its first 8 KiB, or not UTF-8, is counted as not read; its name is still checked.

## What it lists

One line per finding: `<root>/<file>:<line>: <kind>: <detail>`, `<root> commit <12 hex>:<line>: …` for a commit message, `<root> tag <12 hex>:<line>: …` for a tag's name and tagger and `<root> tag <12 hex> message:<line>: …` for its message, `ref:<name>:0: …` for a ref name, or `<root> history <12 hex>:<file>:<line>: …` for an earlier version or path, named by the commit that brought it in (line 0 is the file's name, or the commit's or tag's identities). A root is named by its folder; roots that share a folder name are numbered in the order given, `docs[1]`, `docs[2]`.

| kind | what |
|---|---|
| `machine_path` | a path into one machine's home folder (`/Users/<name>`, `/home/<name>`, `C:\Users\<name>`; placeholders such as `<you>`, `$USER`, `you`, `user` and the CI runner's `runner` are not), a scratch folder (`/private/tmp`, `/private/var`, `/var/folders`), or a `file:` address |
| `private_name` | a term from `--names` (one per line, `#` for comments, matched whole-word and case-blind), and with `--machine` this machine's user name, host name and home folder |
| `address` | an e-mail address outside the example domains (`example.com`, `.org`, `.net`, `.example`, `.invalid`, `.test`, `localhost`), and private network addresses (10/8, 172.16/12, 192.168/16) |
| `credential` | tokens of GitHub, GitLab, Anthropic, OpenAI, AWS, Slack, PyPI and npm, private key blocks, and a key, secret, token or password assigned a quoted value of 12 characters or more; shown only by kind and first four characters, and cut to their first four characters wherever else they appear, in a broken link or an external link |
| `attribution` | lines crediting an assistant (co-author and session trailers, a line saying an assistant generated the text, a line saying an assistant created or helped with it, the assistant's no-reply address, the robot emoji), and a commit whose author or committer, or a tag whose tagger, names an assistant or a bot |
| `private_repository` | a reference to a repository that stays private, each named by `--private-repo` |
| `broken_link` | in Markdown and HTML, a relative link or image whose target is not among the published files or their folders (a link out of the root is broken), or whose anchor is not a heading (GitHub's anchors, numbered when repeated) or an `id`/`name` of the target; links in fenced and inline code and templated links are not read |

After the findings it prints the totals by kind, the number of external links (listed in `--json`, never fetched), the number of files not read, the number of earlier versions read, and every commit identity and tagger with its count.

`--json FILE` writes the findings, the external links, the files not read, the identities, the taggers and the number of commits.

## Known limits

A result of the scan holds only for the cases its tests exercise. These cases are known and not handled yet:

- Git's replacement objects are in force, so a replacement can hide the commit message it replaces.
- A repository location inherited from the environment, such as `GIT_DIR`, is not cleared, so the scan can read another repository's files and history in place of the root's.
- In a root that is not a git work tree, a folder that cannot be listed is skipped without a word, not reported as unreadable.
- A symbolic link in a parent folder of a tracked file is followed, so the scan can read a file outside the root.
- A credential in a file's path or a ref's name is cut in the finding's detail but shown whole in its location.
- An annotated tag reached only through another tag, or through a ref outside `refs/tags`, is not read.
- A folder whose content occurs under two names in the history is read under one of them only.
- A blob that git reaches with no file name, such as one an annotated tag names directly, is not read.

## Proving it

`tests/ci/test_publication.py` plants each kind in a scratch tree and a scratch git repository and requires exactly the planted lines, and nothing on a clean tree. The private names file is never kept in the repository: it would publish what it lists.
