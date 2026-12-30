import base64
import gzip

from gdnext.savefile import decrypt_windows_save, extract_profile, parse_save_xml


def encrypt_fixture(xml: bytes) -> bytes:
    encoded = base64.urlsafe_b64encode(gzip.compress(xml))
    return bytes(byte ^ 0x0B for byte in encoded)


def fixture_xml() -> bytes:
    return b'''<?xml version="1.0"?>
<d>
  <k>playerName</k><s>TestPlayer</s>
  <k>playerUserID</k><i>12345</i>
  <k>GS_completed</k>
  <d>
    <k>c_100</k><s>1</s>
    <k>c_200</k><s>1</s>
    <k>n_1</k><s>1</s>
    <k>d_300</k><s>1</s>
  </d>
  <k>GS_7</k>
  <d>
    <k>200</k><s>92</s>
    <k>300</k><s>47</s>
    <k>400</k><s>100</s>
  </d>
  <k>GLM_03</k>
  <d>
    <k>level-1</k>
    <d>
      <k>k1</k><i>300</i>
      <k>k18</k><i>45</i>
      <k>k19</k><i>68</i>
      <k>k20</k><i>100</i>
    </d>
  </d>
  <k>GS_value</k>
  <d>
    <k>1</k><s>15000</s>
    <k>2</k><s>1200</s>
    <k>4</k><s>2</s>
    <k>5</k><s>1</s>
    <k>6</k><s>75</s>
  </d>
</d>'''


def test_windows_save_decrypts_to_xml():
    encrypted = encrypt_fixture(fixture_xml())
    assert decrypt_windows_save(encrypted).startswith(b"<?xml")


def test_profile_extracts_online_completions_and_best_progress():
    save = parse_save_xml(decrypt_windows_save(encrypt_fixture(fixture_xml())))
    profile = extract_profile(save)

    assert profile["player_name"] == "TestPlayer"
    assert profile["player_user_id"] == "12345"
    assert profile["online_completed_ids"] == [100, 200]
    assert profile["official_completed_ids"] == [1]
    assert profile["played_online_ids"] == [300]
    assert profile["played_online_levels"][300] == {
        "attempts": 45, "normal_percent": 68, "practice_percent": 100
    }
    assert profile["best_progress"] == {200: 92, 300: 68, 400: 100}
    assert profile["stats"]["attempts"] == 1200
    assert profile["stats"]["completed_demons"] == 1


def test_short_boolean_tags():
    save = parse_save_xml(b"<d><k>playerName</k><s>BoolTest</s><k>enabled</k><t/><k>disabled</k><f/></d>")
    assert save["enabled"] is True
    assert save["disabled"] is False
