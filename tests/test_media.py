from PIL import Image, ImageDraw

from backend.media import draft_metadata, frame_score


def test_chapters_use_spoken_transition_timestamps_and_respect_end():
    rows = [(0, 2, "Today we learn about Python."),
            (4, 6, "Now consider this example."),
            (12.5, 14, "Next, create a list."),
            (25.2, 26.5, "Finally, iterate over each item."),
            (37, 38, "Finally, review the result.")]
    description = draft_metadata(rows, 40)["description"]
    assert "00:00:00 Introduction" in description
    assert "00:00:12 Next, create a list." in description
    assert "00:00:25 Finally, iterate over each item." in description
    assert "00:00:04" not in description
    assert "00:00:37" not in description
    assert "omitted" in draft_metadata(rows[:3], 40)["chapters_reason"]


def test_frame_scoring_prefers_detail_over_blank_frames():
    blank = Image.new("RGB", (320, 180), "black")
    sharp = Image.new("RGB", (320, 180), "gray")
    ImageDraw.Draw(sharp).rectangle((20, 20, 290, 160), outline="white", width=6)
    assert frame_score(blank) == 0
    assert frame_score(sharp) > frame_score(Image.new("RGB", sharp.size, "gray"))
