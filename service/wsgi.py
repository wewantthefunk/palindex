from service.app import app
from service.broker import search_broker
from service.cache import index_cache

index_cache.load_if_present()
search_broker.start()
