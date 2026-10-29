from ceres.languages.postprocess import clean_chat, undo_byte_level_bpe


def test_raw_byte_level_tokens_are_decoded():
    raw = "```goĊfuncĠf()Ġ{ĊĉreturnĊ}Ċ```"
    assert clean_chat(raw) == "```go\nfunc f() {\n\treturn\n}\n```"


def test_normal_text_untouched():
    t = "Ġ is a marker in text with spaces"
    assert undo_byte_level_bpe(t) == t
