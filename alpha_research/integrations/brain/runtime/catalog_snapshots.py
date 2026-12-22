from threading import Lock

from weakref import WeakValueDictionary

_THREAD_LOCKS = WeakValueDictionary()

_THREAD_LOCKS_GUARD = Lock()
