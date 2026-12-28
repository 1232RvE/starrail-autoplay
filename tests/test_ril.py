"""Unit tests for FlashCUA RIL streaming parser, tolerant extraction, and validator."""

from starrail_cua.ril import (
    RilReader,
    extract_program,
    extract_thought,
    parse_full_program,
    validate_step,
)


def test_streaming_reader_click_and_key():
    reader = RilReader()
    chunks = ["«cl", "ick!640,", "360»"]
    steps = []
    for c in chunks:
        steps.extend(reader.feed(c))
    assert len(steps) == 1
    assert steps[0].kind == "event"
    assert steps[0].name == "click"
    assert steps[0].args == ["640", "360"]
    assert validate_step(steps[0]) is None


def test_streaming_reader_incremental_type():
    reader = RilReader()
    s1 = reader.feed('«type!"星穹')
    s2 = reader.feed('铁道"»')
    assert [s.text for s in s1 if s.kind == "text"] == ["星穹"]
    assert [s.text for s in s2 if s.kind == "text"] == ["铁道"]


def test_extract_program_tolerant_brackets_and_think():
    raw = "<think>查看指南</think>打开星际和平指南\n<key!f4>"
    prog, ended = extract_program(raw, over=True, one=True)
    assert ended
    assert prog == "«key!f4»"
    assert extract_thought(raw) == "查看指南"


def test_extract_program_single_event_enforcement():
    raw = "点击开始并等待 «click!980,640>wait!2000»"
    prog, ended = extract_program(raw, over=True, one=True)
    assert ended
    assert prog == "«click!980,640»"


def test_hsr_game_extensions_validation():
    for prog in (
        "«hold!shift,w,1200»",
        "«turn!220,0»",
        "«wait!4500»",
        '«ask!"请选择剧情选项"»',
        '«note!640,360,"这是每日实训入口"»',
        "«click!511,413,(alt,)»",
    ):
        steps = parse_full_program(prog)
        assert len(steps) == 1, prog
        assert validate_step(steps[0]) is None, prog


def test_invalid_steps_return_helpful_errors():
    bad_hold = parse_full_program("«hold!w,99999»")[0]
    assert validate_step(bad_hold) is not None

    bad_click = parse_full_program("«click!abc,100»")[0]
    assert validate_step(bad_click) is not None

    bad_event = parse_full_program("«fly!10,20»")[0]
    assert validate_step(bad_event) is not None
