# alembic/versions/

## Responsibility

Ordered schema (and data) migration revisions. Single linear chain — each revision's `down_revision` is exactly the previous one.

## Design

Naming: `YYYYMMDD_NNNN_purpose.py`. Some revisions embed data migrations (reconstructing rows) and are written to be re-runnable after a stamp (deploy may re-take the revision, noted in their docstrings).

## Flow

Revision chain:

1. `20261118_0001` — initial schema (from `None`)
2. `20261119_0002` — import batches
3. `20261119_0003` — retire `cmendres400`
4. `20261120_0004` — duplication audit tables
5. `20261120_0005` — duplication state
6. `20261121_0006` — manual assignment (risky data migration reconstructing assignments)
7. `20261121_0007` — family holds
8. `20261121_0008` — sponsor packets
9. `20261122_0009` — sponsor dispatch
10. `20261123_0010` — duplication entry key (re-stampable)
11. `20261126_0011` — claim takeover (assignment counts recomputed from children)
12. `20261129_0012` — phone checks (re-stampable)
13. `20261129_0013` — phone caller name / line status (re-stampable)
14. `20261129_0014` — reconcile send outcomes
15. `20261130_0015` — OTP email login
16. `20261201_0016` — drop user display name (head)

## Integration

Target metadata is `ccat.db.models.Base`; each revision mirrors model changes there. Applied by `ccat.db.engine.run_migrations`, `ccat db-upgrade`, and deployment.
