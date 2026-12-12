"""Local admin identity boundary. Provisioning is trusted CLI/test code only."""
from .store import Store
from .reporting import summary


def provision_admin(store, admin_id):
    Store._identifier(admin_id)
    with store.tx() as c:
        c.execute('INSERT INTO administrators(id,active) VALUES (?,1)',(admin_id,))
        audit(c,'system','local_operator','admin_provisioned',admin_id)


def audit(c,kind,actor,action,target):
    c.execute('INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES (?,?,?,?)',(kind,actor,action,target))


def overview(c):
    users=c.execute('SELECT COUNT(*) AS total,COALESCE(SUM(eligible),0) AS verified FROM users').fetchone()
    salary=c.execute('SELECT COALESCE(SUM(amount),0) FROM salary_receipts').fetchone()[0]
    review=c.execute('SELECT COUNT(*) FROM dead_letters WHERE resolved_at IS NULL').fetchone()[0]
    return {'total_users':users['total'],'eligible_fixture_users':users['verified'],'ineligible_fixture_users':users['total']-users['verified'],'confirmed_salary_minor':salary,'unresolved_dead_letters':review,'currency':'NGN','environment':'local-fixture'}


def user_detail(c,store,user):
    info=summary(c,store,user)
    info['user_id']=user
    info['collection_bound']=bool(c.execute('SELECT 1 FROM collection_bindings WHERE user_id=?',(user,)).fetchone())
    info['destinations']=[dict(r) for r in c.execute('SELECT id,kind FROM destinations WHERE user_id=? ORDER BY id LIMIT 100',(user,))]
    info['rules']=[dict(r) for r in c.execute('SELECT r.id,r.destination_id,r.method,r.value,r.priority,r.active FROM rules r JOIN destinations d ON d.id=r.destination_id WHERE d.user_id=? ORDER BY r.priority,r.seq LIMIT 100',(user,))]
    info['recent_runs']=[dict(r) for r in c.execute('SELECT id,receipt_id,cycle,trigger,status FROM runs WHERE user_id=? ORDER BY cycle DESC,id LIMIT 100',(user,))]
    return info
