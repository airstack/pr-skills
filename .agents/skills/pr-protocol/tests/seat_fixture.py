"""Create a disposable, already-bound v2 authority for the shell reader/writer tests."""
import json


def bind(env,root,lane=None):
    env.update(AOS_BOARD_HOME=str(root),AOS_DIR=str(root),AOS_EXECUTION="e-1",AOS_RUNTIME="unknown")
    sid=env["AOS_AGENT"]
    run=dict(id="e-1",thread="",session="",harness="unknown",codexThread="",subagent="",model="opus",
             effort="high",alias="box1",version="v0.5.0")
    seat=dict(id=sid,skill=env["AOS_SKILL"],lane=lane,executions=[run])
    (root/"fleet.json").write_text(json.dumps(dict(schema=1,fleet="f-test",primary="build",epoch=1,repository="example/example",seats={sid:seat},
                                                  history={"hist-dead":"old"},aliases={})))


def claude(root,thread,session,role="pr-coordinator"):
    env=dict(AOS_AGENT="s-test",AOS_SKILL=role)
    bind(env,root)
    file=root/"fleet.json"
    d=json.loads(file.read_text())
    seat=d["seats"]["s-test"]
    seat.update(mode="role",parent=None,status="active",scope={})
    seat["executions"][0].update(thread=thread,session=session,harness="claude")
    file.write_text(json.dumps(d))
    return file


def mixed_history(root, action, release, target):
    """The same short name on two machines. Only the first assignment continued."""
    old = ["rev[pr-review-owner|opus:high]@a", "rev[pr-review-owner|opus:high]@b"]
    data = dict(schema=1, repository="acme/widgets", aliases=dict(zip(old, ["s-live", "hist-old"])),
                history={"hist-old": old[1]}, seats={"s-live": dict(skill="pr-review-owner", executions=[])})
    (root / "fleet.json").write_text(json.dumps(data))
    rows = [f"<!-- @aos action={action} skill=pr-review-owner agent={owner} -->" for owner in old]
    suffix = " for=hist-old" if target else ""
    rows.append(f"<!-- @aos action={release} skill=pr-review-owner agent=s-live seat-lane=web{suffix} v=2 -->")
    return rows
