"""Stage quality gates shared by generation and editing."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
import json
from pathlib import Path

from speedcut.core.profile import span
from speedcut.project import atomic_text, json_text
from speedcut.subs import timecode


class Verdict(str, Enum):
    PASS = "PASS"
    AUTO_FIX = "AUTO_FIX"
    ESCALATE = "ESCALATE"
    BLOCK = "BLOCK"


# The catalog keeps IDs stable across workflows and successive milestones.
CATALOG = {
    1: ("원본 불변", "publish", "M1"),
    2: ("프로젝트 경로", "prepare", "M1"),
    3: ("멀티트랙 싱크", "sync", "M3"),
    4: ("STT 단어 시각", "transcribe", "M1"),
    5: ("고유명사 힌트", "transcribe", "M3"),
    6: ("습관어 컷 규칙", "plan", "M2"),
    7: ("화면 지시어 보호", "plan", "M2"),
    8: ("무음 음량", "plan", "M2"),
    9: ("잔여 쉼 길이", "plan", "M2"),
    10: ("컷 경계 발화", "cut", "M2"),
    11: ("총 컷 비율", "plan", "M2"),
    12: ("복구 산출물", "cut", "M2"),
    13: ("오프닝 후킹", "plan", "M3"),
    14: ("줌 타이밍", "design", "M3"),
    15: ("줌 빈도", "design", "M3"),
    16: ("PIP 위치", "design", "M3"),
    17: ("PIP 자동 숨김", "design", "M3"),
    18: ("OCR 스캔", "design", "M3"),
    19: ("블러 커버리지", "design", "M3"),
    20: ("얼굴과 그래픽 겹침", "design", "M3"),
    21: ("자막 최대 글자수", "subtitles", "M1"),
    22: ("그래픽 텍스트 대비", "design", "M1"),
    23: ("자막 고아 큐", "subtitles", "M1"),
    24: ("자막 마침표", "subtitles", "M1"),
    25: ("자막 발화 정렬", "subtitles", "M1"),
    26: ("최종 오디오 재-STT", "verify", "M1"),
    27: ("자막 세이프존", "subtitles", "M3"),
    28: ("번역 자막 타임코드", "package", "M4"),
    29: ("통합 라우드니스", "master", "M1"),
    30: ("최대 트루 피크", "master", "M1"),
    31: ("BGM 덕킹", "mix", "M1"),
    32: ("컷 경계 페이드", "cut", "M2"),
    33: ("정지·블랙 프레임", "verify", "M1"),
    34: ("그래픽 견본 문구", "design", "M1"),
    35: ("삽입 클립 무결성", "verify", "M3"),
    36: ("이전판 백업", "prepare", "M1"),
    37: ("목차 타임코드", "package", "M4"),
    38: ("썸네일 규칙", "package", "M4"),
    39: ("쇼츠 구성 규칙", "package", "M4"),
    40: ("AI 생성 고지", "verify", "M1"),
    "39b": ("프로필 최대 정지 화면", "verify", "P2.5"),
    "39c": ("비트 지각 변화", "verify", "P2.6"),
    "27b": ("그래픽 어절 줄바꿈", "design", "P2.7"),
    "20b": ("배경 스타일 프리셋", "design", "P2.7"),
    "20c": ("씬 내 핵심 요소 연속성", "design", "P2.8"),
    "31b": ("효과음 피크 대 음성 RMS", "mix", "P2.5"),
    "OUTPUT": ("출력 스트림·자막 범위", "verify", "M1"),
}


def _id(number: int | str) -> str:
    return f"QG-{number:02d}" if isinstance(number, int) else f"QG-{number}"


@dataclass(frozen=True)
class Measurement:
    passed: bool | None
    value: object = None
    detail: str = ""
    timecode: float | None = None


@dataclass(frozen=True)
class Check:
    number: int | str
    measure: Callable[[], Measurement]
    threshold: object
    failure: Verdict = Verdict.BLOCK
    fix: Callable[[Measurement], None] | None = None


class Blocked(Exception):
    def __init__(self, number: int | str, name: str):
        super().__init__(f"{_id(number)} {name}")


class Gate:
    def __init__(self, output: Path, preflight: list[str] | None = None, *, workflow: str = "gen"):
        self.output = output
        self.preflight = preflight or []
        self.workflow = workflow
        self.review_sections: list[tuple[str, list[str]]] = []
        self.registry: dict[int | str, Check] = {}
        self.results: dict[int | str, dict] = {}

    def add(self, *checks: Check) -> None:
        for check in checks:
            if check.number not in CATALOG or check.number in self.registry:
                raise ValueError(f"유효하지 않거나 중복된 품질 게이트 {_id(check.number)}")
            self.registry[check.number] = check

    def restore(self, results: list[dict]) -> None:
        reverse_ids = {_id(number): number for number in CATALOG}
        for saved in results:
            row = dict(saved)
            if row["verdict"] is not None:
                row["verdict"] = Verdict(row["verdict"])
            self.results[reverse_ids[row["id"]]] = row

    def run(self, stage: str) -> None:
        for number, check in self.registry.items():
            if CATALOG[number][1] == stage and number not in self.results:
                with span("qa", _id(number)):
                    self._run_check(check)

    def _run_check(self, check: Check) -> None:
        name, stage, _ = CATALOG[check.number]
        measurement = check.measure()
        attempts = []
        while measurement.passed is False and check.fix and len(attempts) < 2:
            attempts.append(measurement.value)
            check.fix(measurement)
            measurement = check.measure()
        if measurement.passed is None:
            verdict = None
        elif measurement.passed:
            verdict = Verdict.AUTO_FIX if attempts else Verdict.PASS
        else:
            verdict = check.failure
        row = {
            "id": _id(check.number), "name": name, "stage": stage,
            "value": measurement.value, "threshold": check.threshold,
            "verdict": verdict, "detail": measurement.detail,
        }
        if measurement.timecode is not None:
            row["timecode"] = measurement.timecode
        if attempts:
            row["before_fixes"] = attempts
        if verdict is None:
            row["skipped"] = measurement.detail
        self.results[check.number] = row
        if verdict == Verdict.BLOCK:
            raise Blocked(check.number, name)

    def report(self) -> tuple[dict, str]:
        missing = []
        for number, (name, stage, milestone) in CATALOG.items():
            if number in self.results:
                continue
            reason = "not reached" if number in self.registry else (
                f"pending: {milestone}" if milestone in {"M3", "M4"}
                or (milestone == "M2" and self.workflow == "edit") else "not applicable"
            )
            missing.append({
                "id": _id(number), "name": name, "stage": stage, "value": None,
                "threshold": None, "verdict": None, "skipped": reason, "detail": reason,
            })
        measured = [row for row in self.results.values() if row["verdict"] is not None]
        passed = sum(row["verdict"] in (Verdict.PASS, Verdict.AUTO_FIX) for row in measured)
        return {
            "passed": passed, "total": len(measured),
            "checks": [*self.results.values(), *missing], "preflight": self.preflight,
        }, self._review(passed, len(measured))

    def structured(self, run_id: str) -> dict:
        basic, _ = self.report()
        measured = [row for row in self.results.values()
                    if row["verdict"] is not None and row["id"] != _id("OUTPUT")]
        summary = {
            "total": len(measured),
            **{verdict.value.lower(): sum(row["verdict"] == verdict for row in measured)
               for verdict in Verdict},
        }
        top = []
        for severity in (Verdict.BLOCK, Verdict.ESCALATE):
            for row in self.results.values():
                if row["verdict"] != severity:
                    continue
                times = [row["timecode"]] if "timecode" in row else []
                if isinstance(row["value"], list):
                    times.extend(item["timecode"] for item in row["value"]
                                 if isinstance(item, dict) and "timecode" in item)
                top.append({
                    "qg_id": row["id"], "severity": severity,
                    "title": row["detail"] or row["name"],
                    "timecodes": [timecode(stamp, ".") for stamp in sorted(set(times))],
                    "evidence_frames": [],
                })
        return {**basic, "run_id": run_id, "summary": summary, "review_list_top": top}

    def _review(self, passed: int, total: int) -> str:
        lines = ["# 검토 목록", "", f"통과 {passed}/{total}", ""]
        for title, rows in self.review_sections:
            if title == "개인정보 블러" and rows:
                lines.extend(["", f"## {title}", "", *rows, ""])
        for status in (Verdict.BLOCK, Verdict.ESCALATE):
            for row in self.results.values():
                if row["verdict"] != status:
                    continue
                stamp = f" · {timecode(row['timecode'], '.')}" if "timecode" in row else ""
                lines.append(f"- **{status.value} / {row['id']}** {row['name']}{stamp}")
                if row["detail"]:
                    lines.append(f"  - {row['detail']}")
                if isinstance(row["value"], list):
                    for issue in row["value"]:
                        detail = json.dumps(issue, ensure_ascii=False)
                        if isinstance(issue, dict) and "timecode" in issue:
                            detail = f"{timecode(issue['timecode'], '.')} · {detail}"
                        lines.append(f"  - {detail}")
        for title, rows in self.review_sections:
            if rows and title != "개인정보 블러":
                lines.extend(["", f"## {title}", "", *rows])
        if len(lines) == 4:
            lines.append("- 검토할 항목이 없습니다.")
        if self.preflight:
            lines.extend(["", "## 사전 체크", "", *self.preflight])
        return "\n".join(lines) + "\n"

    def write(self) -> None:
        report, review = self.report()
        atomic_text(self.output / "qa.json", json_text(report))
        atomic_text(self.output / "review_list.md", review)
        print("\n검사        판정        항목")
        for row in self.results.values():
            status = row["verdict"].value if row["verdict"] else "SKIPPED"
            print(f"{row['id']:<11} {status:<11} {row['name']}")
        print(f"통과 {report['passed']}/{report['total']}", flush=True)


def issues(items: list[dict], detail: str = "") -> Measurement:
    stamp = items[0].get("timecode") if items else None
    return Measurement(not items, items, detail if items else "", stamp)
