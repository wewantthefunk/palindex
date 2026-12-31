# palindex

[![Tests](https://github.com/wewantthefunk/palindex/actions/workflows/tests.yml/badge.svg)](https://github.com/wewantthefunk/palindex/actions/workflows/tests.yml)

Palindex searches a lot of data quickly. The data can be the names of all your files, or any other list, such as books and their authors. You choose what to search by, and each match comes back with the rest of its information.

![Searching a list of books for "the" in any key and "wells" in the author](docs/search.png)

The work is done up front. Palindex builds sorted indexes once, so a search only has to look in the right place instead of checking everything. With a real index of one million files, the API returns the first 100 names containing `readme` in about 2 ms.

There are three ways to search:

- **Web page**: results appear as you type.
- **Command line**: use it in scripts.
- **HTTP API**: use it from other programs.

## Why a reversed index?

In a sorted list of filenames, everything starting with `readme` sits together, so binary search finds it in a few steps. That doesn't help with `*.md`: names that share an ending are scattered through the list, and every one has to be checked.

Palindex keeps a second sorted list with each filename reversed. `draft.md` is stored as `dm.tfard`, so every `.md` file starts with `dm.` and they sit together again. A suffix search becomes a prefix search on the reversed list, and binary search works for both.

The reversed list doesn't repeat the full records. Each entry holds a reversed name and a pointer to its rows in the first list. For a real index of one million files, that makes it 26 MB instead of 154 MB.

## What about text in the middle?

Neither list helps with `*adme*`, so a third index takes the idea one step further. Slide a window along `readme.md` and you get `readme.md`, `eadme.md`, `adme.md`, `dme.md` and so on. Sort the windows of every filename, and all the names containing `adme` sit together, because one of their windows starts with it. A contains search becomes a prefix search too.

Storing every window as a full row would take gigabytes. Palindex stores each distinct filename once, and each window as a 4-byte number saying where it starts. This is known as a suffix array. For a real index of one million files, it takes 79 MB.

## Example

```console
$ echo "/home/you/projects" > data/list.idx
$ python3 index.py
$ python3 find.py '*.md'
Searching ...
/home/you/projects/palindex/README.md
/home/you/projects/blog/draft.md

2 files found.
```

Put patterns containing `*` in quotes so your shell doesn't expand them first.

## Searching other data

A filename is only one kind of searchable key. Palindex can also index a CSV file: pick the column to search, and every match comes back with the rest of its row. The repository includes a small list of books to try:

```console
$ python3 index.py --csv examples/books.csv --key title
Indexed 12 records by title. Search them with: --in books
$ python3 find.py --in books '*machine'
The Time Machine
  author: H. G. Wells
  year: 1895
  description: An inventor travels to the year 802,701 and finds humanity split in two.

1 record found.
```

Each CSV file becomes a separate collection in its own folder, such as `data/books/`, so it never touches the file index.

A collection can have more than one key. Here a plain pattern looks at both the title and the author, and naming the key narrows the search:

```bash
python3 index.py --csv examples/books.csv --key title,author
python3 find.py --in books '*wells*'                          # in the title or the author
python3 find.py --in books 'title=*world*' 'author=*wells*'   # both must match
```

The records are still stored once, sorted by the first key. Each extra key gets its own small sorted, reversed and contains files, which hold only its values and pointers to the records. Matches from each key are combined as pointers, and only the final results are read.

## Searching without loading the index

The index files are sorted, so `find.py` doesn't need to read them into memory. It jumps to the middle of the file, reads one line, decides which half to look in, and repeats. With 500,000 files, that takes about 20 steps, plus reading the matches.

The API works differently: it loads the file index once at startup and searches it in memory. CSV collections are searched on disk there too.

## Benchmark

Median times in milliseconds for 500,000 generated filenames:

| Search | Matches | In memory (API) | On disk | Whole `find.py` command |
|--------|--------:|----------:|--------:|------------------------:|
| Exact | 1 | 0.004 | 0.12 | 44 |
| Prefix | 1 | 0.006 | 0.11 | 45 |
| Suffix | 1 | 0.007 | 0.14 | 43 |
| Suffix, `*.md` | 27,843 | 15 | 106 | 161 |
| Contains | 1 | 0.008 | 0.34 | 43 |
| Contains, `*e*` | 448,436 | 36 | 1,239 | 1,237 |

- **In memory** doesn't include loading, which took about 0.8 s. It also leaves out the API's HTTP overhead.
- **On disk** includes opening the index files. They were already in the operating system's disk cache, so the first search after a restart will be slower.
- **Whole command** is what you wait for. For narrow searches, nearly all of it is Python starting up. When `find.py` loaded the index on every run, the same searches took about 610 ms.
- **Very common text is still a full scan.** When most files match, as with `*e*`, collecting the matches is the slow part and an index can't help. Palindex notices and scans instead.
- **Without the extra indexes**, narrow suffix and contains searches would be full scans too: 20 and 24 ms in memory, instead of under 0.01 ms.
- **Pointers cost a little time on broad suffix searches**, because every match is looked up in the forward index.
- **The cost is disk space and indexing time.** The forward, reversed and contains files take 37, 21 and 67 MB, and took about 9 s to sort and write.

Measured on an AMD Ryzen 7 6800H with Python 3.14.4 on Linux. Run it yourself with `python3 benchmark.py`.

## How it works

```
list.idx  →  index.py  →  sorted_files.csv + rev_sorted_files.csv + contains.idx  →  find.py <pattern>
```

1. Configure which directories to index in `data/list.idx`.
2. Run `index.py` to walk those directories and write the sorted indexes to `data/`.
3. Run `find.py` with a search pattern to query the index.

All searches are case-insensitive.

The search itself knows nothing about files. It finds a key and returns the record attached to it, whatever that record holds:

| Module | Job |
|--------|-----|
| `engine.py` | Builds, reads and searches the indexes, for any records with a text key |
| `contains_index.py` | The suffix array behind contains searches |
| `index.py` | Collects the records: one per file in your folders, or one per row of a CSV file |
| `find.py` | The command line: prints paths, file contents and CSV records |
| `service/` | The HTTP API and the web page |

## Requirements

- **With Docker**: Docker, `make` and a POSIX shell. Python isn't needed on your computer.
- **Command-line tools** (`index.py`, `find.py`) and the benchmark: Python 3, standard library only.
- **Web API** (`service/`): also needs Flask and Gunicorn, listed in `requirements.txt`. The Docker image installs them for you.

## Installation

Clone the repository and use the scripts from the project directory:

```bash
git clone https://github.com/wewantthefunk/palindex.git
cd palindex
```

List the directories you want to index in `data/list.idx`, one path per line:

```bash
echo "/home/you/projects" > data/list.idx
```

Then use Docker or Python. Both use the same `data/` folder, so you can switch between them.

## Run with Docker

```bash
make build                    # build the image
make index                    # build the index
make up                       # start the search API
make install                  # add the palindex command (once)
palindex '*.md'               # search, from any folder
make down                     # stop the API
```

To index and search a CSV file:

```bash
make index-csv CSV=examples/books.csv KEY=title
palindex --in books '*world*'
```

- **The index is persistent.** `data/` is mounted from your computer, so the index survives stopping, removing or rebuilding the container.
- **Your folders are mounted read-only**, and only while `make index` runs. Use full paths in `data/list.idx`.
- **Run `make index` again** after changing `data/list.idx` or your files. If the API is running, it reloads the new index.
- **`palindex` takes the same options as `find.py`**, for example `palindex --small '*.md'`. Only `--read` needs Python on your computer, because the API container can't see your files.
- **`make install`** links the command into `~/.local/bin`, which needs to be on your `PATH`. Without it, use `make search PATTERN='*.md'` from the project folder.

`docker compose up -d --build` also starts the API. Stop it with `docker compose down` before using `make up`.

### Change the port

The web page and API use port 8080. If something else already does, choose another in a `.env` file, then run `make up` again:

```bash
cp .env.example .env     # then edit PALINDEX_PORT
make up
```

`make`, `docker compose`, `palindex` and `find.py` all read it. The addresses in this README assume 8080.

### Keep the index fresh

Palindex searches the index, not your disk, so new files appear only after you index again. How often is up to you. A cron job can do it, for example every night at 3:00 (add it with `crontab -e`):

```
0 3 * * * cd /path/to/palindex && make index
```

If the API is running, it loads the new index without a restart. CSV collections are refreshed the same way, with `make index-csv` and its options.

## Run with Python

```bash
python3 index.py
python3 find.py readme.md
python3 find.py '*.py'
python3 find.py --info
```

### Optional: run from anywhere

The `palindex` command above needs the Docker API. To call the Python scripts from any directory instead, add the repo to your `PATH` or symlink them:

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

## Scripts

### `index.py` — build the index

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

#### Index a CSV file (`--csv`)

```bash
python3 index.py --csv examples/books.csv --key title
python3 index.py --csv examples/books.csv --key author --name authors
```

- **`--key`** is the column to search by. Its values don't have to be unique. For several keys, separate the columns with commas: `--key title,author`. Each one adds three files and some indexing time.
- **`--name`** is what to call the collection. The default is the CSV's filename without its extension.
- **The file must be UTF-8**, with column names on the first line and the same number of values in every row. Rows with an empty first key are skipped and counted.
- **Run it again** after the CSV changes. It replaces that collection, and only once the new index is complete.

With Docker, use `make index-csv CSV=<file> KEY=<column>`, plus `COLLECTION=<name>` if you want a different name.

### `find.py` — search the index

Searches the index files on disk by pattern, without loading them into memory. Matches are printed as `folder/filename`, with the matched substring highlighted in red.

```bash
python3 find.py <pattern>
```

#### Search patterns

| Pattern | Example | Method |
|---------|---------|--------|
| Exact match | `readme.md` | Binary search |
| Prefix (`*`) | `readme*` | Binary search on forward index |
| Suffix (`*` prefix) | `*.md` | Binary search on reverse index |
| Contains (`*…*`) | `*readme*` | Binary search on contains index, or a full scan if most files match |
| Index info | `--info` | Prints file count and indexed folders |

#### Examples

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

#### Cached search (`--cache`)

When the Docker API is running (`make up`), search the API's in-memory index instead of the files on disk:

```bash
python3 find.py --cache readme.md
python3 find.py --cache '*2d2.png'
python3 find.py --cache --verbose 'readme*'
python3 find.py --cache --info
python3 find.py --cache --url http://localhost:8080 readme.md
```

This uses the same output format as local search. The API URL defaults to `http://localhost:8080`, or the [port in `.env`](#change-the-port), and can be set with `--url` or the `PALINDEX_API_URL` environment variable.

#### Read file contents (`--read`)

Print the contents of matched files instead of their paths. When `--read` is used, `--verbose` is ignored.

```bash
python3 find.py --read requirements.txt
python3 find.py --cache --read requirements.txt
```

#### Minimal output (`--small`)

Print only the full path for each match, one per line. When `--small` is used, `--verbose` is ignored.

```bash
python3 find.py --small requirements.txt
python3 find.py --cache --small 'readme*'
```

#### Search a CSV collection (`--in`)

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

Collections are always searched on disk, even with `--cache` or the `palindex` command. They are also available over HTTP: see [Search a collection](#search-a-collection).

## Web API (Docker)

The search indexes are loaded once into memory and served over HTTP — similar to how Redis keeps data hot for fast lookups. Search requests are queued and processed by background worker threads that all share the same in-memory cache.

### Architecture

```
API request → input queue (FIFO) → search workers → output queue → API response
                     ↑                      ↓
                 request GUID           shared cache
                                            ↑
                               refresh waits for active searches, then swaps
```

- Each search request gets a unique `request_id` (GUID) and is placed on the input queue.
- Configurable search worker threads dequeue requests in FIFO order under a queue lock.
- Workers perform searches against the shared cache under a read lock.
- Results are written to the output queue and matched back to the caller by `request_id`.
- Cache refresh takes a write lock, waits for in-flight searches to finish, then swaps in new CSV data.

### Start the service

```bash
make build
make index    # optional: only needed to search files
make up
```

Without a file index, the service starts anyway and you can add and search CSV collections. If you run `make index` later, the running service picks it up.

The project's `data/` folder is mounted as `/data` inside the API container, so it can save uploaded CSV collections. Nothing else from your computer is mounted, so file indexes are still refreshed with `make index`, not from the page. The container runs as your user.

The API has no authentication, so it is published on `127.0.0.1` only. Don't expose it on other interfaces without putting access control in front of it.

Other websites open in your browser can't use it either. Requests have to be addressed to `localhost` or `127.0.0.1`, and requests that change something are refused if they come from another site's page. To use a different address, list it in `ALLOWED_HOSTS`.

### Search page

Open <http://localhost:8080> after `make up`. Choose files or a CSV collection, and results appear as you type.

- **Match** decides whether your text has to be contained in the name, start it, end it or equal it. You can also type a pattern such as `*.md` yourself.
- **Collections with several keys** get a box for each key. Everything you fill in has to match.
- **The search is kept in the address**, so you can reload or bookmark it.
- **Add CSV** uploads a file. It shows the first rows and lets you choose the columns to search. Uploading under a name you already use replaces that collection.
- **Download CSV** and **Delete collection** appear when a collection is chosen. A download has the key columns first and the rows sorted by the first key.

The page is plain HTML, CSS and JavaScript in `service/static/`, with no build step and nothing loaded from other sites.

### Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | The search page |
| `GET` | `/health` | Service health, index status, worker count |
| `GET` | `/cache` | Index cache and broker queue stats |
| `POST` | `/cache/refresh` | Reload CSV indexes into memory |
| `GET` | `/search?pattern=<pattern>` | Search files, with optional `verbose=true` and `limit=<number>` |
| `GET` | `/search?in=<collection>&pattern=<pattern>` | Search a CSV collection, with the same options. Repeat `pattern` to require several matches |
| `POST` | `/search` | The same as JSON: `{"pattern": "*2d2.png", "verbose": true}`. For collections, `pattern` can be a list |
| `GET` | `/collections` | List the CSV collections, with their keys, columns and sizes |
| `PUT` | `/collections/<name>?key=<column>` | Index the CSV file in the request body. Repeat `key` for more keys. Add `replace=1` to replace a collection |
| `DELETE` | `/collections/<name>` | Delete a collection |
| `GET` | `/collections/<name>/csv` | Download a collection as CSV |
| `POST` | `/preview` | Return the columns and first rows of the CSV in the request body |

### Examples

```bash
# Health check
curl http://localhost:8080/health

# Cache and queue stats
curl http://localhost:8080/cache

# Reload indexes after running index.py (no container restart needed)
curl -X POST http://localhost:8080/cache/refresh

# Suffix search
curl 'http://localhost:8080/search?pattern=*2d2.png'

# Verbose search stats
curl 'http://localhost:8080/search?pattern=readme*&verbose=true'

# POST search
curl -X POST http://localhost:8080/search \
  -H 'Content-Type: application/json' \
  -d '{"pattern": "readme.md"}'
```

Example response:

```json
{
  "request_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "pattern": "*2d2.png",
  "match_term": "2d2.png",
  "count": 1,
  "queue_wait_seconds": 0.001234,
  "results": [
    {
      "filename": "R2D2.png",
      "folder": "/home/you/Downloads",
      "path": "/home/you/Downloads/R2D2.png"
    }
  ]
}
```

With `verbose=true`, a `stats` object is included with `files_searched`, `comparisons`, `linear_scan`, and `elapsed_seconds`. With `limit`, `count` is still the total number of matches.

### Search a collection

```bash
curl 'http://localhost:8080/search?in=books&pattern=title=*world*&pattern=author=*wells*'

curl -X POST http://localhost:8080/search \
  -H 'Content-Type: application/json' \
  -d '{"in": "books", "pattern": ["title=*world*", "author=*wells*"]}'
```

Both return:

```json
{
  "in": "books",
  "patterns": ["title=*world*", "author=*wells*"],
  "keys": ["title", "author"],
  "columns": ["title", "author", "year", "description"],
  "count": 1,
  "results": [
    {
      "title": "The War of the Worlds",
      "author": "H. G. Wells",
      "year": "1898",
      "description": "Martians land in England, and no human weapon can stop them."
    }
  ]
}
```

Collections skip the queue and the cache. They are read from disk on each request, so a new or rebuilt collection can be searched straight away, without a refresh.

### Upload a collection

```bash
curl -X PUT --data-binary @examples/books.csv \
  'http://localhost:8080/collections/books?key=title&key=author'
```

The file is indexed in a separate process, so searches keep working meanwhile. The CSV itself isn't kept, only its index.

### Configuration

Environment variables (set in `docker-compose.yml`, `Makefile`, or `docker run`):

| Variable | Default | Description |
|----------|---------|-------------|
| `PALINDEX_DATA_DIR` | `/data` | Folder with `list.idx`, used by `index.py` and `find.py` |
| `INDEX_FORWARD_PATH` | `/data/sorted_files.csv` | Forward index CSV |
| `INDEX_REVERSE_PATH` | `/data/rev_sorted_files.csv` | Reverse index CSV |
| `INDEX_CONTAINS_PATH` | `/data/contains.idx` | Contains index |
| `SEARCH_WORKERS` | `4` | Background search worker threads |
| `SEARCH_TIMEOUT` | `120` | Max seconds to wait for a queued search |
| `MAX_UPLOAD_MB` | `100` | Largest CSV upload |
| `ALLOWED_HOSTS` | | Extra addresses the API answers to, separated by commas |
| `PORT` | `8080` | Port inside the container. To change the one on your computer, see [Change the port](#change-the-port) |

The container runs one Gunicorn worker process so the cache and queues are shared in memory. Increase `SEARCH_WORKERS` to process more searches concurrently. `make index` reloads a running API for you. After running `index.py` directly, call `POST /cache/refresh`.

## Tests

```bash
pip install -r requirements.txt
python3 -m unittest
```

GitHub Actions runs the same tests on every push to `main` and every pull request. It also builds the Docker image, then indexes and searches with it.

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

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text.
