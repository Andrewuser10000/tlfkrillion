from yoyo import step

from backend.db.question_pack import PACK_V1, _install_new_prompts


def apply_step(conn):
    _install_new_prompts(conn, PACK_V1.with_name("question_bank_v5.txt"))


steps = [step(apply_step)]
