# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Rate a ported monster: its static checks, its donor-against-port sheets and its live fights,
scored by the rubric of `mhfu_port.rating` into one scorecard.

    studio port rate ports/zinogre.toml --parts static,live --lanes 4,5 --out workspace/ratings

`static`, `render` and `live` make a part each; `stats` holds the statistics, `compare` the
regression rules, `rate` the flow that assembles the card.
"""
