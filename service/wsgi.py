from service.app import app
from service.broker import search_broker
from service.cache import index_cache

index_cache.load()
search_broker.start()
