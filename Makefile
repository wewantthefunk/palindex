.PHONY: build up down

IMAGE := filefind-api
CONTAINER := filefind-api
PORT := 8080

build:
	docker build -t $(IMAGE) .

up:
	@docker stop $(CONTAINER) 2>/dev/null || true
	docker run -d --rm --name $(CONTAINER) \
		-p $(PORT):8080 \
		-v "$(CURDIR):/data:ro" \
		-e INDEX_FORWARD_PATH=/data/sorted_files.csv \
		-e INDEX_REVERSE_PATH=/data/rev_sorted_files.csv \
		-e SEARCH_WORKERS=4 \
		$(IMAGE)

down:
	@docker stop $(CONTAINER) 2>/dev/null || true
