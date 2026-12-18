# Copyright (c) 2026, DVNKS Systems and contributors
"""ETD, ETA and Free Time Expires are not copied by Duplicate either (Simran,
R5). Re-runs r4_job_duplicate_no_copy, which marks every field in
NOT_COPIED; fields already marked are left as they are."""

from forwarding.patches.v1_0.r4_job_duplicate_no_copy import execute as mark_not_copied


def execute():
	mark_not_copied()
