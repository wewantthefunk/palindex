# Command line

`index.py` builds the index and `find.py` searches it. For installation and the Docker commands, see the [README](../README.md).

## Run from anywhere

The `palindex` command installed by `make install` needs the Docker API. To call the Python scripts from any directory instead, add the repo to your `PATH` or symlink them:

```bash
# Add to PATH (add this line to ~/.bashrc or ~/.zshrc)
export PATH="$PATH:/path/to/palindex"

# Or symlink into a directory already on your PATH
ln -s /path/to/palindex/find.py ~/.local/bin/palindex-find
ln -s /path/to/palindex/index.py ~/.local/bin/palindex-index
```

Then, from any directory:

```bash
# With PATH
index.py
find.py '*.md'

# With symlinks
palindex-index
palindex-find '*.md'
```

`list.idx` and the CSV indexes always stay in the project's `data/` folder, wherever you run the commands from. Set `PALINDEX_DATA_DIR` to use a different folder.

## Configuration: `data/list.idx`

A plain-text file with one root directory per line. Both scripts use it:

- `index.py` walks each listed directory recursively.
- `find.py --info` prints the configured folders.

Relative paths are resolved from the project directory. `make index` needs full paths.

Example:

```
/home/you/projects
/home/you/Documents
```

Re-run `index.py` after changing `list.idx` or when you want a fresh index.

## `index.py` — build the index

Scans every file under the directories in `list.idx` and writes three index files to `data/`:

| File | Purpose |
|------|---------|
| `sorted_files.csv` | Forward index — search key is the lowercase filename |
| `rev_sorted_files.csv` | Reverse index — every distinct filename reversed, pointing to its rows in the forward index (for suffix searches) |
| `contains.idx` | Contains index — every window of every distinct filename, sorted (for contains searches) |

The forward index has the columns `Search`, `Filename` and `Folder Location`. The reversed index has `Reversed`, `Offset`, `Row` and `Count`: where that name's rows start in the forward index, in bytes and in rows, and how many there are. A line above the column names holds the format version, the number of rows and an ID shared by all three files, so files from different builds are never mixed. Line breaks in filenames are escaped, so each row takes exactly one line.

```bash
python3 index.py
```

Indexing large trees can take a while and produce large index files.

### Index a CSV file (`--csv`)

```bash
python3 index.py --csv examples/books.csv --key title
python3 index.py --csv examples/books.csv --key author --name authors
```

- **`--key`** is the column to search by. Its values don't have to be unique. For several keys, separate the columns with commas: `--key title,author`. Each one adds three files and some indexing time.
- **`--name`** is what to call the collection. The default is the CSV's filename without its extension.
- **The file must be UTF-8**, with column names on the first line and the same number of values in every row. Rows with an empty first key are skipped and counted.
- **Run it again** after the CSV changes. It replaces that collection, and only once the new index is complete.

With Docker, use `make index-csv CSV=<file> KEY=<column>`, plus `COLLECTION=<name>` if you want a different name.

## `find.py` — search the index

Searches the index files on disk by pattern, without loading them into memory. Matches are printed as `folder/filename`, with the matched substring highlighted in red.

```bash
python3 find.py <pattern>
```

### Search patterns

| Pattern | Example | Method |
|---------|---------|--------|
| Exact match | `readme.md` | Binary search |
| Prefix (`*`) | `readme*` | Binary search on forward index |
| Suffix (`*` prefix) | `*.md` | Binary search on reverse index |
| Contains (`*…*`) | `*readme*` | Binary search on contains index, or a full scan if most files match |
| Index info | `--info` | Prints file count and indexed folders |

### Examples

```bash
# Show index stats and configured folders
python3 find.py --info

# Exact filename
python3 find.py readme.md

# Files starting with "readme"
python3 find.py 'readme*'

# Files ending with ".md"
python3 find.py '*.md'

# Files containing "readme"
python3 find.py '*readme*'

# Print file contents instead of paths
python3 find.py --read requirements.txt
python3 find.py --cache --read requirements.txt
```

If no pattern is given, `find.py` prints a usage message.

### Cached search (`--cache`)

When the Docker API is running (`make up`), search the API's in-memory index instead of the files on disk:

```bash
python3 find.py --cache readme.md
python3 find.py --cache '*2d2.png'
python3 find.py --cache --verbose 'readme*'
python3 find.py --cache --info
python3 find.py --cache --url http://localhost:8080 readme.md
```

This uses the same output format as local search. The API URL defaults to `http://localhost:8080`, or the [port in `.env`](api.md#change-the-port), and can be set with `--url` or the `PALINDEX_API_URL` environment variable.

### Read file contents (`--read`)

Print the contents of matched files instead of their paths. When `--read` is used, `--verbose` is ignored.

```bash
python3 find.py --read requirements.txt
python3 find.py --cache --read requirements.txt
```

### Minimal output (`--small`)

Print only the full path for each match, one per line. When `--small` is used, `--verbose` is ignored.

```bash
python3 find.py --small requirements.txt
python3 find.py --cache --small 'readme*'
```

### Search a CSV collection (`--in`)

```bash
python3 find.py --in books 'the*'
python3 find.py --in books --small '*world*'
python3 find.py --in books --info
```

All four search types work. If the collection has several keys:

- **A plain pattern** matches if any key does.
- **`author=*wells*`** looks only at that key.
- **With several patterns**, a record has to match all of them.

Only key columns are searched. `--small` prints only the first key, and results are in its order. `--read` is for files, so it doesn't work here.

Collections are always searched on disk, even with `--cache` or the `palindex` command. They are also available over HTTP: see [Search a collection](api.md#search-a-collection).

## Keep the index fresh

Palindex searches the index, not your disk, so new files appear only after you index again. How often is up to you. A cron job can do it, for example every night at 3:00 (add it with `crontab -e`):

```
0 3 * * * cd /path/to/palindex && make index
```

If the API is running, it loads the new index without a restart. CSV collections are refreshed the same way, with `make index-csv` and its options.

## Generated files

| File | Created by | Description |
|------|------------|-------------|
| `sorted_files.csv` | `index.py` | Forward-sorted filename index |
| `rev_sorted_files.csv` | `index.py` | Reverse-sorted filename index |
| `contains.idx` | `index.py` | Sorted windows of every filename |

All are written to `data/`, or to `data/<collection>/` for a CSV file. They are listed in `.gitignore` and are meant to be generated locally.

## Tips

- **Keep `list.idx` focused** — indexing very large trees (e.g. entire home directories or `/usr`) produces huge indexes and slows both indexing and searching.
- **Upgrading from an older index** — if `find.py` says the index is in an older format, or that there is no contains index, run `python3 index.py`, or `make build` and then `make index`.
