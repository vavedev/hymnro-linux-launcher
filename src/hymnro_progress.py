"""Line-oriented download progress shared by launcher backends."""


class DownloadProgress:
    def __init__(self, total):
        self.total = total if total and total > 0 else 0
        self.last = -1
        self.last_received = -1

    def report(self, received, *, force=False):
        unit = received * 100 // self.total if self.total else received // (256 * 1024)
        if unit != self.last or (force and received != self.last_received):
            print(f"HYMNRO_DOWNLOAD {received} {self.total}", flush=True)
            self.last = unit
            self.last_received = received


def download_finished():
    print("HYMNRO_DOWNLOAD_END", flush=True)
