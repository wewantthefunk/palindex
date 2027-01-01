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

## Quick start

You need:

- **With Docker**: Docker, `make` and a POSIX shell. Python isn't needed on your computer.
- **Command-line tools** (`index.py`, `find.py`) and the benchmark: Python 3, standard library only.
- **Web API** (`service/`): also needs Flask and Gunicorn, listed in `requirements.txt`. The Docker image installs them for you.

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

### Run with Docker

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

The web page and API use port 8080. You can [change the port](docs/api.md#change-the-port), and [keep the index fresh](docs/cli.md#keep-the-index-fresh) with a cron job.

### Run with Python

```bash
python3 index.py
python3 find.py readme.md
python3 find.py '*.py'
python3 find.py --info
```

## More

- [Command line](docs/cli.md): every `index.py` and `find.py` option, running them from anywhere, index files and tips
- [Web page and API](docs/api.md): the search page, endpoints, settings and architecture

## Tests

```bash
pip install -r requirements.txt
python3 -m unittest
```

GitHub Actions runs the same tests on every push to `main` and every pull request. It also builds the Docker image, then indexes and searches with it.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text.
