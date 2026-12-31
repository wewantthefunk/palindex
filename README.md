# palindex

Palindex finds files by name. It walks the folders you choose once, saves a sorted index of the filenames, and answers searches from that index instead of the disk. Use it from the command line, or run the optional HTTP API, which keeps the index in memory between searches.

## Why a reversed index?

In a sorted list of filenames, everything starting with `readme` sits together, so binary search finds it in a few steps. That doesn't help with `*.md`: names that share an ending are scattered through the list, and every one has to be checked.

Palindex keeps a second sorted list with each filename reversed. `draft.md` is stored as `dm.tfard`, so every `.md` file starts with `dm.` and they sit together again. A suffix search becomes a prefix search on the reversed list, and binary search works for both.

The cost is a second index file, about the same size as the first.

## Example

```console
$ echo "/home/you/projects" > list.idx
$ python3 index.py
$ python3 find.py '*.md'
Searching ...
/home/you/projects/palindex/README.md
/home/you/projects/blog/draft.md

2 files found.
```

Put patterns containing `*` in quotes so your shell doesn't expand them first.

## Benchmark

500,000 generated filenames, with the index already in memory:

| Search | Matches | Median time | Method |
|--------|--------:|------------:|--------|
| Exact | 1 | 0.003 ms | Binary search |
| Prefix | 1 | 0.006 ms | Binary search |
| Suffix | 1 | 0.006 ms | Binary search on the reversed index |
| Suffix, `*.md` | 27,843 | 7 ms | Binary search, then collecting every match |
| Contains | 1 | 43 ms | Full scan |
| Suffix without the reversed index | 1 | 39 ms | Full scan, for comparison |

**Loading the index is not included in those times.** It took about 0.6 s for each of the two indexes. The command-line tool loads one index on every run, so loading takes far longer than the search itself. The API loads both once at startup and keeps them in memory.

**Contains searches (`*text*`) are full scans.** Neither index helps them, so they check every filename and slow down as the index grows.

Measured on an AMD Ryzen 7 6800H with Python 3.14.4 on Linux. The searches ran directly in Python, without the API's HTTP overhead. Run it yourself with `python3 benchmark.py`.

## How it works

```
list.idx  →  index.py  →  sorted_files.csv + rev_sorted_files.csv  →  find.py <pattern>
```

1. Configure which directories to index in `list.idx`.
2. Run `index.py` to walk those directories and write sorted CSV indexes.
3. Run `find.py` with a search pattern to query the index.

All searches are case-insensitive.

## Requirements

- **Command-line tools** (`index.py`, `find.py`) and the benchmark: Python 3, standard library only.
- **Web API** (`service/`): also needs Flask and Gunicorn, listed in `requirements.txt`. The Docker image installs them for you.

## Installation

Clone the repository and use the scripts from the project directory:

```bash
git clone https://github.com/wewantthefunk/palindex.git
cd palindex
```

Create a `list.idx` file with the directories you want to index (one path per line):

```bash
echo "/home/you/projects" > list.idx
```

Build the initial index:

```bash
python3 index.py
```

### Optional: run from anywhere

To call `find.py` without `cd` into the project directory, add the repo to your `PATH` or symlink the scripts:

```bash
# Add to PATH (add this line to ~/.bashrc or ~/.zshrc)
export PATH="$PATH:/path/to/palindex"

# Or symlink into a directory already on your PATH
ln -s /path/to/palindex/find.py ~/.local/bin/palindex
ln -s /path/to/palindex/index.py ~/.local/bin/palindex-index
```

Then, from any directory:

```bash
# With PATH
index.py
find.py '*.md'

# With symlinks
palindex-index
palindex '*.md'
```

`list.idx` and the CSV indexes always stay in the project directory, wherever you run the commands from.

## Quick start

```bash
# 1. Edit list.idx with the folders you want to index (one path per line)
echo "/home/you/projects" >> list.idx

# 2. Build the index
python3 index.py

# 3. Search
python3 find.py readme.md
python3 find.py '*.py'
python3 find.py --info
```

Both scripts read and write `list.idx` and the CSV indexes in the project directory, not the current working directory.

## Configuration: `list.idx`

A plain-text file with one root directory per line. Both scripts use it:

- `index.py` walks each listed directory recursively.
- `find.py --info` prints the configured folders.

Relative paths are resolved from the project directory.

Example:

```
/home/you/projects
/home/you/Documents
```

Re-run `index.py` after changing `list.idx` or when you want a fresh index.

## Scripts

### `index.py` — build the index

Scans every file under the directories in `list.idx` and writes two sorted CSV files:

| File | Purpose |
|------|---------|
| `sorted_files.csv` | Forward index — search key is the lowercase filename |
| `rev_sorted_files.csv` | Reverse index — search key is the filename reversed (for suffix searches) |

Each CSV has columns: `Search`, `Filename`, `Folder Location`.

```bash
python3 index.py
```

No command-line arguments. Indexing large trees can take a while and produce large CSV files.

### `find.py` — search the index

Loads the CSV indexes and searches by pattern. Matches are printed as `folder/filename`, with the matched substring highlighted in red.

```bash
python3 find.py <pattern>
```

#### Search patterns

| Pattern | Example | Method |
|---------|---------|--------|
| Exact match | `readme.md` | Binary search |
| Prefix (`*`) | `readme*` | Binary search on forward index |
| Suffix (`*` prefix) | `*.md` | Binary search on reverse index |
| Contains (`*…*`) | `*readme*` | Linear scan |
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

When the Docker API is running (`make up`), search via the in-memory cache instead of loading CSV files locally:

```bash
python3 find.py --cache readme.md
python3 find.py --cache '*2d2.png'
python3 find.py --cache --verbose 'readme*'
python3 find.py --cache --info
python3 find.py --cache --url http://localhost:8080 readme.md
```

This uses the same output format as local search. The API URL defaults to `http://localhost:8080` and can be set with `--url` or the `PALINDEX_API_URL` environment variable.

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

Build the index first, then start the container:

```bash
python3 index.py
make build
make up
```

The CSV files are mounted read-only from the project directory into `/data` inside the container.

The API has no authentication, so it is published on `127.0.0.1` only. Don't expose it on other interfaces without putting access control in front of it.

### Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Service health, index status, worker count |
| `GET` | `/cache` | Index cache and broker queue stats |
| `POST` | `/cache/refresh` | Reload CSV indexes into memory |
| `GET` | `/search?pattern=<pattern>` | Search with optional `verbose=true` |
| `POST` | `/search` | JSON body: `{"pattern": "*2d2.png", "verbose": true}` |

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

With `verbose=true`, a `stats` object is included with `files_searched`, `comparisons`, `linear_scan`, and `elapsed_seconds`.

### Configuration

Environment variables (set in `docker-compose.yml`, `Makefile`, or `docker run`):

| Variable | Default | Description |
|----------|---------|-------------|
| `INDEX_FORWARD_PATH` | `/data/sorted_files.csv` | Forward index CSV |
| `INDEX_REVERSE_PATH` | `/data/rev_sorted_files.csv` | Reverse index CSV |
| `SEARCH_WORKERS` | `4` | Background search worker threads |
| `SEARCH_TIMEOUT` | `120` | Max seconds to wait for a queued search |
| `PORT` | `8080` | HTTP port |

The container runs one Gunicorn worker process so the cache and queues are shared in memory. Increase `SEARCH_WORKERS` to process more searches concurrently. After rebuilding indexes with `index.py`, run `POST /cache/refresh` to pick up new CSV data.

## Generated files

| File | Created by | Description |
|------|------------|-------------|
| `sorted_files.csv` | `index.py` | Forward-sorted filename index |
| `rev_sorted_files.csv` | `index.py` | Reverse-sorted filename index |

These are listed in `.gitignore` and are meant to be generated locally.

## Tips

- **Keep `list.idx` focused** — indexing very large trees (e.g. entire home directories or `/usr`) produces huge indexes and slows both indexing and searching.
- **Re-index when needed** — run `index.py` again after adding folders or when files on disk have changed significantly.
- **`--info` loads the full index** — on large indexes this can take tens of seconds even though it only prints metadata.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text.
