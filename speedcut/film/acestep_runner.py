"""ACE-Step 실행기: ACE-Step 전용 가상환경의 파이썬으로 띄워, 모델을 한 번 올려 둔 채 요청을 받아 곡을 만듭니다.

speedcut 패키지를 가져오지 않습니다(ACE-Step 가상환경에는 speedcut가 없음). 통신은 한 줄짜리 JSON입니다.
  입력(stdin):  {"caption", "lyrics", "bpm", "key", "duration", "seed", "out"}
  출력(stdout): {"ready": true, "load": 초} 한 번, 이후 요청마다 {"ok": true, "path": ..., "seconds": ...} 또는 {"ok": false, "error": ...}
ACE-Step이 찍는 로그는 stderr로 보냅니다.
"""

import json
import os
import shutil
import sys
import time


def main() -> None:
    root = sys.argv[1]
    sys.path.insert(0, root)
    os.chdir(root)
    real_stdout = sys.stdout
    sys.stdout = sys.stderr   # 라이브러리 출력이 통신 줄과 섞이지 않게

    def reply(value: dict) -> None:
        real_stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
        real_stdout.flush()

    started = time.time()
    try:
        from acestep.handler import AceStepHandler
        from acestep.inference import GenerationConfig, GenerationParams, generate_music
        from acestep.llm_inference import LLMHandler

        dit = AceStepHandler()
        message, ok = dit.initialize_service(project_root=root, config_path="acestep-v15-turbo", device="auto",
                                             offload_to_cpu=False)
        if not ok:
            raise RuntimeError("DiT: " + str(message))
        llm = LLMHandler()
        message, ok = llm.initialize(checkpoint_dir=os.path.join(root, "checkpoints"), lm_model_path="acestep-5Hz-lm-0.6B",
                                     backend="pt", device="auto", offload_to_cpu=False, dtype=None)
        if not ok:
            raise RuntimeError("LM: " + str(message))
    except Exception as exc:  # noqa: BLE001
        reply({"ready": False, "error": f"{type(exc).__name__}: {exc}"[:500]})
        return
    reply({"ready": True, "load": round(time.time() - started, 1)})

    for line in sys.stdin:
        try:
            ask = json.loads(line)
            out = ask["out"]
            work = out + ".work"
            os.makedirs(work, exist_ok=True)
            params = GenerationParams(
                task_type="text2music", thinking=True, caption=ask["caption"][:500], lyrics=ask.get("lyrics") or "[Instrumental]",
                instrumental=True, bpm=ask.get("bpm"), keyscale=ask.get("key") or "", timesignature="4",
                vocal_language="unknown", duration=float(ask["duration"]), inference_steps=8, guidance_scale=1.0,
                seed=int(ask.get("seed", -1)))
            begin = time.time()
            result = generate_music(dit, llm, params=params, config=GenerationConfig(batch_size=1, audio_format="wav"),
                                    save_dir=work)
            if not result.success or not result.audios or not result.audios[0].get("path"):
                raise RuntimeError(str(result.status_message)[:300])
            shutil.move(result.audios[0]["path"], out)
            shutil.rmtree(work, ignore_errors=True)
            reply({"ok": True, "path": out, "seconds": round(time.time() - begin, 1)})
        except Exception as exc:  # noqa: BLE001
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    main()
