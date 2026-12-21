from app.pipeline.chunking import chunk_text


def test_short_text_single_chunk():
    assert chunk_text("hello world", 4000) == ["hello world"]


def test_empty_text():
    assert chunk_text("", 4000) == []


def test_no_data_loss_across_chunks():
    text = "a" * 50 + " " + "b" * 50 + " " + "c" * 50
    chunks = chunk_text(text, 60)
    assert len(chunks) > 1
    assert "".join(chunks) == text


def test_chunks_respect_size_limit():
    text = ("word " * 2000).strip()
    chunks = chunk_text(text, 100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks) == text
