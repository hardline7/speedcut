"""Stage dependencies in execution order for checkpointed workflows."""

GEN = {
    "gen_prepare": (),
    "gen_motion": ("gen_prepare",),
    "gen_captions": ("gen_prepare",),
    "gen_audio": ("gen_prepare", "gen_captions"),
    "gen_compose": ("gen_motion", "gen_captions", "gen_audio"),
    "gen_publish": ("gen_compose",),
}
EDIT = {
    "01_sync": (),
    "02_transcribe": ("01_sync",),
    "03_take_selection": ("02_transcribe",),
    "04_clean_cut": ("02_transcribe", "03_take_selection"),
    "05_content_cut": ("04_clean_cut",),
    "06_visual_fx": ("05_content_cut",),
    "07_rough_render": ("06_visual_fx",),
    "08_reedit": ("07_rough_render",),
    "09_verify": ("08_reedit",),
    "10_final_render": ("09_verify",),
    "11_package": ("10_final_render",),
    "12_report": ("11_package",),
    "13_upload": ("12_report",),
}
FILM = {
    "film_research": (),
    "film_script": ("film_research",),
    "film_voice": ("film_script",),
    "film_render": ("film_voice",),
    "film_publish": ("film_render",),
}
DEPENDENCIES = GEN | EDIT | FILM


def stage_progress(name: str, *, completed: bool) -> float | None:
    for graph in (GEN, EDIT, FILM):
        if name in graph:
            return (tuple(graph).index(name) + int(completed)) / len(graph)
    return None
