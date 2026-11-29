from textutil.slug import slugify


def test_plain():
    assert slugify("Hello World") == "hello-world"


def test_punctuation_edges():
    assert slugify("  Hello, World!  ") == "hello-world"
