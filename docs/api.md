# Web page and API

The search indexes are loaded once into memory and served over HTTP — similar to how Redis keeps data hot for fast lookups. Search requests are queued and processed by background worker threads that all share the same in-memory cache.

## Start the service

```bash
make build
make index    # optional: only needed to search files
make up
```

Without a file index, the service starts anyway and you can add and search CSV collections. If you run `make index` later, the running service picks it up.

The project's `data/` folder is mounted as `/data` inside the API container, so it can save uploaded CSV collections. Nothing else from your computer is mounted, so file indexes are still refreshed with `make index`, not from the page. The container runs as your user.

The API has no authentication, so it is published on `127.0.0.1` only. Don't expose it on other interfaces without putting access control in front of it.

Other websites open in your browser can't use it either. Requests have to be addressed to `localhost` or `127.0.0.1`, and requests that change something are refused if they come from another site's page. To use a different address, list it in `ALLOWED_HOSTS`.

## Search page

Open <http://localhost:8080> after `make up`. Choose files or a CSV collection, and results appear as you type.

- **Match** decides whether your text has to be contained in the name, start it, end it or equal it. You can also type a pattern such as `*.md` yourself.
- **Collections with several keys** get a box for each key. Everything you fill in has to match.
- **The search is kept in the address**, so you can reload or bookmark it.
- **Add CSV** uploads a file. It shows the first rows and lets you choose the columns to search. Uploading under a name you already use replaces that collection.
- **Download CSV** and **Delete collection** appear when a collection is chosen. A download has the key columns first and the rows sorted by the first key.

The page is plain HTML, CSS and JavaScript in `service/static/`, with no build step and nothing loaded from other sites.

## Change the port

The web page and API use port 8080. If something else already does, choose another in a `.env` file, then run `make up` again:

```bash
cp .env.example .env     # then edit PALINDEX_PORT
make up
```

`make`, `docker compose`, `palindex` and `find.py` all read it. The addresses in the README and these docs assume 8080.

## Endpoints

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

## Examples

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

## Search a collection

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

## Upload a collection

```bash
curl -X PUT --data-binary @examples/books.csv \
  'http://localhost:8080/collections/books?key=title&key=author'
```

The file is indexed in a separate process, so searches keep working meanwhile. The CSV itself isn't kept, only its index.

## Configuration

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

## Architecture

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
