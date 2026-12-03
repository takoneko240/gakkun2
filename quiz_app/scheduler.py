from collections import deque

from . import allowance as allowance_module
from . import excel_data, questions, quiz_window, surara
from . import scores as scores_module
from . import wait_state
from .applog import logger

RECHECK_MS = 5000
RECENT_HISTORY = 5


class Scheduler:
    def __init__(
        self, root, config, excel_path, scores_path, monitor_geometry=None,
        music_folder=None, allowance_path=None, wait_state_path=None,
    ):
        self.root = root
        self.config = config
        self.excel_path = excel_path
        self.scores_path = scores_path
        self.scores = scores_module.load_scores(scores_path)
        self.monitor_geometry = monitor_geometry
        self.music_folder = music_folder
        self.allowance_path = allowance_path
        self.total_yen = allowance_module.load_total(allowance_path) if allowance_path else 0
        self.wait_state_path = wait_state_path
        min_wait = self.config["wrong_wait_min_seconds"]
        self.wrong_wait_seconds = self._clamp_wrong_wait(
            wait_state.load_wait_seconds(wait_state_path, min_wait) if wait_state_path else min_wait,
        )
        self.quiz_open = False
        self.regular_episode_key = None
        self.recent_keys = deque(maxlen=RECENT_HISTORY)
        self.tab_watcher = surara.TabWatcher(
            self.config["pause_tab_keyword"], self.config["pause_check_seconds"],
            self.config["pause_max_minutes"],
        )
        self.tab_watcher.start()

    def _pick_question(self):
        kanji_list = excel_data.load_kanji_list(self.excel_path)
        if scores_module.prune_missing_kanji(self.scores, kanji_list):
            scores_module.save_scores(self.scores_path, self.scores)
        question = questions.pick_question(
            self.config, kanji_list, self.scores, recent_keys=self.recent_keys,
        )
        self.recent_keys.append(question.key)
        return question

    def start(self):
        self._trigger_regular()

    def _schedule_next_regular(self):
        interval_ms = int(self.config["interval_minutes"] * 60 * 1000)
        self.root.after(interval_ms, self._trigger_regular)

    def _paused(self):
        # 「すらら」などの学習中は出題しない。時刻が来た出題はタブが閉じるまで待つ。
        # ただしタブが pause_max_minutes 分以上開きっぱなしなら止めない。
        return self.tab_watcher.should_pause()

    def _trigger_regular(self):
        if self.quiz_open or self._paused():
            self.root.after(RECHECK_MS, self._trigger_regular)
            return

        question = self._pick_question()
        self.regular_episode_key = question.key
        logger.info("定期出題: %s %s", question.kind, question.key)
        self._open_quiz(question)
        # 次の5分後の予約は、このエピソード(誤答リトライを含む)が正解で
        # 終わった時点で _on_result から行う。ここで即座に予約すると、
        # 出題に気づくのが遅れたり誤答リトライが挟まったりした場合に、
        # 実際に正解してから5分経たずに次の問題が出てしまう。

    def _trigger_retry(self, question):
        if self.quiz_open or self._paused():
            self.root.after(RECHECK_MS, lambda: self._trigger_retry(question))
            return

        logger.info("誤答リトライ出題: %s %s", question.kind, question.key)
        self._open_quiz(question)

    def _open_quiz(self, question):
        self.quiz_open = True
        quiz_window.show_quiz(
            self.root,
            question,
            self._on_result,
            monitor_geometry=self.monitor_geometry,
            music_folder=self.music_folder,
            idle_music_minutes=self.config["idle_music_minutes"],
            total_yen=self.total_yen,
            allowance_per_correct=self.config["allowance_per_correct"],
            wrong_wait_seconds=self.wrong_wait_seconds,
            speak_answer=self.config["speak_math_answer"],
            show_blocks=self.config["show_blocks"],
            block_view_seconds=self.config["block_view_seconds"],
            question_music_seconds=self.config["question_music_seconds"],
        )

    def _on_result(self, correct, question):
        self.quiz_open = False
        logger.info("回答結果: %s %s -> %s", question.kind, question.key, "正解" if correct else "不正解")

        scores_module.apply_result(self.scores, question.key, correct)
        scores_module.save_scores(self.scores_path, self.scores)

        if correct and self.allowance_path:
            self.total_yen += self.config["allowance_per_correct"]
            allowance_module.save_total(self.allowance_path, self.total_yen)

        self._update_wrong_wait(correct)

        if not correct:
            retry_ms = int(self.config["retry_minutes"] * 60 * 1000)
            self.root.after(retry_ms, lambda: self._trigger_retry(question))
        elif question.key == self.regular_episode_key:
            self.regular_episode_key = None
            self._schedule_next_regular()

    def _clamp_wrong_wait(self, seconds):
        return max(
            self.config["wrong_wait_min_seconds"],
            min(self.config["wrong_wait_max_seconds"], seconds),
        )

    def _update_wrong_wait(self, correct):
        # 今回の誤答の待ち時間は表示済みなので、次の誤答から反映される。
        step = self.config["wrong_wait_step_seconds"]
        self.wrong_wait_seconds = self._clamp_wrong_wait(
            self.wrong_wait_seconds + (-step if correct else step),
        )
        logger.info("誤答時の待ち時間: %d秒", self.wrong_wait_seconds)
        if self.wait_state_path:
            wait_state.save_wait_seconds(self.wait_state_path, self.wrong_wait_seconds)

    def withdraw(self):
        logger.info("出金: %d円", self.total_yen)
        self.total_yen = 0
        if self.allowance_path:
            allowance_module.save_total(self.allowance_path, self.total_yen)

    def force_quiz_now(self):
        if self.quiz_open:
            return
        question = self._pick_question()
        logger.info("強制出題(テスト): %s %s", question.kind, question.key)
        self._open_quiz(question)
