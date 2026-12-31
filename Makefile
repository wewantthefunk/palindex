.PHONY: build index index-csv up down search install

IMAGE := palindex-api
CONTAINER := palindex-api

# The port on this computer: from the environment, then .env, then 8080.
ifndef PALINDEX_PORT
-include .env
endif
PORT := $(or $(strip $(subst ",,$(subst ',,$(PALINDEX_PORT)))),8080)

# Docker removes a stopped container in the background, so wait for its name to be free.
STOP = docker stop $(CONTAINER) 2>/dev/null; \
	for i in 1 2 3 4 5 6 7 8 9 10; do \
		docker inspect $(CONTAINER) >/dev/null 2>&1 || break; sleep 0.5; \
	done

build:
	docker build -t $(IMAGE) .

# Rebuild the index, then reload it if the API is running.
index:
	./docker-index.sh $(IMAGE)
	@if [ -n "$$(docker ps -q -f name=^$(CONTAINER)$$)" ]; then \
		docker exec $(CONTAINER) python -c "import urllib.request as r; r.urlopen(r.Request('http://localhost:8080/cache/refresh', method='POST'))" 2>/dev/null \
		&& echo "Reloaded the index in the running API." \
		|| { echo "The index was built, but the running API couldn't load it. Run: make up"; exit 1; }; \
	fi

# Usage: make index-csv CSV=examples/books.csv KEY=title [COLLECTION=books]
export CSV KEY COLLECTION
index-csv:
	@test -f "$$CSV" && test -n "$$KEY" || { echo "Usage: make index-csv CSV=examples/books.csv KEY=title [COLLECTION=books]"; exit 1; }
	@docker run --rm --network none --user "$$(id -u):$$(id -g)" \
		--mount "type=bind,src=$(CURDIR)/data,dst=/data" \
		--mount "type=bind,src=$$(realpath "$$CSV"),dst=/csv/$$(basename "$$CSV"),readonly" \
		$(IMAGE) python index.py --csv "/csv/$$(basename "$$CSV")" --key "$$KEY" $${COLLECTION:+--name "$$COLLECTION"}

up:
	@test -f data/sorted_files.csv || echo "No files are indexed yet. To search files as well as CSV collections, run: make index"
	@test ! -f data/sorted_files.csv || head -n 1 data/sorted_files.csv | grep -q '^palindex,v3,' || { echo "The index is in an older format. Run: make index"; exit 1; }
	@$(STOP)
	docker run -d --rm --name $(CONTAINER) \
		-p 127.0.0.1:$(PORT):8080 \
		--user "$$(id -u):$$(id -g)" \
		-v "$(CURDIR)/data:/data" \
		-e SEARCH_WORKERS=4 \
		$(IMAGE)
	@echo "Open http://localhost:$(PORT)"

down:
	@$(STOP)

# Make the palindex command available from any folder.
install:
	@mkdir -p "$(HOME)/.local/bin"
	ln -s "$(CURDIR)/palindex" "$(HOME)/.local/bin/palindex"

# Usage: make search PATTERN='*.md' [ARGS=--small]
export PATTERN
search:
	@docker exec -e PATTERN $(CONTAINER) sh -c 'exec python find.py --cache "$$@" "$$PATTERN"' sh $(ARGS)
