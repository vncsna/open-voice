import base64
import unittest

from src.reviewer_controller import (
    MAX_AUDIO_BYTES,
    MAX_CHUNKS,
    ChunkAssembler,
    ChunkError,
)


def _chunks(data: bytes, size: int):
    encoded = base64.b64encode(data).decode("ascii")
    return [encoded[i : i + size] for i in range(0, len(encoded), size)] or [""]


class ChunkAssemblerTests(unittest.TestCase):
    def test_reassembles_in_order(self):
        data = b"RIFF" + bytes(range(256)) * 10
        parts = _chunks(data, 100)
        assembler = ChunkAssembler()
        result = None
        for index, part in enumerate(parts):
            result = assembler.add("nonce-1", index, len(parts), part)
        self.assertEqual(result, data)

    def test_reassembles_out_of_order(self):
        data = b"abcdef" * 100
        parts = _chunks(data, 50)
        assembler = ChunkAssembler()
        for index in reversed(range(len(parts))):
            result = assembler.add("nonce-2", index, len(parts), parts[index])
        self.assertEqual(result, data)

    def test_duplicate_chunk_rejected(self):
        assembler = ChunkAssembler()
        assembler.add("n", 0, 2, base64.b64encode(b"a").decode())
        with self.assertRaises(ChunkError):
            assembler.add("n", 0, 2, base64.b64encode(b"a").decode())

    def test_invalid_base64_rejected(self):
        assembler = ChunkAssembler()
        with self.assertRaises(ChunkError):
            assembler.add("n", 0, 1, "not base64!!")

    def test_invalid_index_and_total(self):
        assembler = ChunkAssembler()
        with self.assertRaises(ChunkError):
            assembler.add("n", 3, 2, "YQ==")
        with self.assertRaises(ChunkError):
            assembler.add("n", -1, 2, "YQ==")
        with self.assertRaises(ChunkError):
            assembler.add("n", 0, 0, "YQ==")

    def test_total_change_rejected(self):
        assembler = ChunkAssembler()
        assembler.add("n", 0, 2, "YQ==")
        with self.assertRaises(ChunkError):
            assembler.add("n", 1, 3, "YQ==")

    def test_size_limit(self):
        assembler = ChunkAssembler(max_bytes=4)
        with self.assertRaises(ChunkError):
            assembler.add("n", 0, 1, base64.b64encode(b"12345").decode())

    def test_stale_uploads_cleaned(self):
        assembler = ChunkAssembler(timeout_seconds=0)
        assembler.add("n", 0, 2, "YQ==")
        assembler.cleanup(now=10**9)
        result = assembler.add("n", 0, 2, "YQ==")
        self.assertIsNone(result)

    def test_discard(self):
        assembler = ChunkAssembler()
        assembler.add("n", 0, 2, "YQ==")
        assembler.discard("n")
        self.assertIsNone(assembler.add("n", 1, 2, "Yg=="))

    def test_ten_minute_recording_fits_limits(self):
        ten_minutes_pcm = 600 * 16000 * 2
        self.assertLessEqual(ten_minutes_pcm, MAX_AUDIO_BYTES)
        base64_chars = ((ten_minutes_pcm + 2) // 3) * 4
        chunks = (base64_chars + (64 * 1024) - 1) // (64 * 1024)
        self.assertLessEqual(chunks, MAX_CHUNKS)


if __name__ == "__main__":
    unittest.main()
