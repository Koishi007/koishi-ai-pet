"""输出落地：台词与表情经注入通道播出，会话结束后迟到的台词被拦下。"""

from pet.playtogether.playtogether_output import parse
from pet.playtogether.session import PlaytogetherSession


class Recorder:
    def __init__(self):
        self.said: list[str] = []
        self.emotions: list[str] = []

    def speak(self, text):
        self.said.append(text)

    def show_emotion(self, name):
        self.emotions.append(name)


def make(**kwargs):
    rec = Recorder()
    session = PlaytogetherSession(speak=rec.speak, show_emotion=rec.show_emotion, **kwargs)
    session.start()
    return session, rec


class TestApplyOutput:
    def test_speech_and_emotion_delivered(self):
        session, rec = make()
        session.apply_output(parse("Summary: 挖矿\nSpeech: 开工了\nEmotion: happy\n"))
        assert rec.said == ["开工了"]
        assert rec.emotions == ["happy"]

    def test_summary_alone_says_nothing(self):
        session, rec = make()
        session.apply_output(parse("Summary: 站着等\n"))
        assert rec.said == []
        assert rec.emotions == []

    def test_silence_marker_says_nothing(self):
        session, rec = make()
        session.apply_output(parse("Summary: 挖矿\nSpeech: none\n"))
        assert rec.said == []

    def test_late_speech_blocked_after_end(self):
        session, rec = make()
        session.end(reason="user")
        session.apply_output(parse("Summary: 挖矿\nSpeech: 我来啦\n"))
        assert rec.said == []

    def test_speech_survives_hold(self):
        from pet.playtogether.session import Hold

        session, rec = make()
        session.set_hold(Hold.DEAD, "角色死亡")
        session.apply_output(parse("Summary: 复活中\nSpeech: 我死了\n"))
        assert rec.said == ["我死了"]
