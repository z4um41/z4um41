"""Write a being's birth model pointers (beings/<being>/birth_models.json) into zaum_models.

    python tools/seed_birth_pointers.py beings/roevweight/birth_models.json | sudo -u postgres psql -d zaum_models
Prints SQL. Each pointer, per side and kind (chat for "sides", each analysis kind under "analyses"), is written
only if that side has none for that kind yet; one that exists is left as it is, and psql says so.
"""
import json
import sys

birth = json.load(open(sys.argv[1]))
q = lambda s: "'" + str(s).replace("'", "''") + "'"
source = json.dumps({"file": sys.argv[1], "advice": birth.get("advice"), "set_at": birth["set_at"]})
rows = [(side, "chat", p) for side, p in birth["sides"].items()]
rows += [(side, kind, p) for side, kinds in (birth.get("analyses") or {}).items() for kind, p in kinds.items()]
print("\\set ON_ERROR_STOP 1\nBEGIN;\nSET ROLE zaum_models;")
for side, kind, p in rows:
    fallbacks = "ARRAY[" + ",".join(q(f) for f in p["fallbacks"]) + "]::text[]"
    exists = f"SELECT 1 FROM models.pointers WHERE being = {q(birth['being'])} AND side = {q(side)} AND kind = {q(kind)}"
    print(f"DO $$ BEGIN IF EXISTS ({exists}) THEN RAISE NOTICE '{birth['being']} {side} {kind} already has a "
          f"pointer; left as it is'; ELSE INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, "
          f"reason, source) VALUES ({q(birth['being'])}, {q(side)}, {q(kind)}, {q(p['route'])}, {fallbacks}, "
          f"{q(birth['set_by'])}, {q(p['why'])}, {q(source)}::jsonb); END IF; END $$;")
print("COMMIT;")
