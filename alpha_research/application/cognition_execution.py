from alpha_research.observability import get_logger

logger = get_logger(__name__)

class CognitionStopped(RuntimeError):
    pass

class StoppablePublisher:
    def __init__(self, publisher, stopped):
        self.publisher, self.stopped = publisher, stopped

    def publish(self, key, record, *, expected):
        if self.stopped():
            raise CognitionStopped()
        return self.publisher.publish(key, record, expected=expected)
