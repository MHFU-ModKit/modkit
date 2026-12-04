# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Port quality rating: scorecards, judgements and owner ratings, the rubric, scoring and the
Markdown view.

    from mhfu_port.rating.markdown import markdown
    from mhfu_port.rating.model import load_scorecard
    from mhfu_port.rating.rubric import default_rubric
    from mhfu_port.rating.score import score_part

    print(markdown(load_scorecard(path)))

The registry names `model.load_scorecard` and `model.dumps_scorecard` (the `port-scorecard`
schema), `load_judgement` and `dumps_judgement` (`port-judgement`), `load_owner_rating` and
`dumps_owner_rating` (`owner-rating`).
"""
