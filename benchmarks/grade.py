"""Independent final checks. Not supplied to the implementation workers."""
from __future__ import annotations

import concurrent.futures
import copy
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def grade(case, workspace):
    sys.path.insert(0, str(Path(workspace).resolve()))
    results = []

    def check(name, fn):
        try:
            fn()
            results.append({"name": name, "passed": True})
        except Exception as exc:
            results.append({"name": name, "passed": False,
                            "error": f"{type(exc).__name__}: {exc}"[:300]})

    def eq(actual, expected):
        assert actual == expected, f"got {actual!r}, expected {expected!r}"

    def raises(kind, fn):
        try:
            fn()
        except Exception as exc:
            assert type(exc) is kind, f"expected {kind.__name__}, got {type(exc).__name__}"
        else:
            raise AssertionError(f"expected {kind.__name__}")

    if case == 'ledger':
        try:
            reconcile = importlib.import_module('invoice_core').reconcile_events
        except Exception as exc:
            return {'passed': 0, 'total': 1, 'cases': [{'name': 'import', 'passed': False, 'error': str(exc)}]}
        def event(i='a', account='客户', amount='0.10'):
            return {'id': i, 'account': account, 'amount': amount}
        check('empty', lambda: eq(reconcile([]), {'balances': {}, 'applied': 0, 'duplicates': 0}))
        check('decimal', lambda: eq(reconcile([event(),event('b',amount='0.20')])['balances'], {'客户':'0.30'}))
        check('duplicate-value-equivalence', lambda: eq(reconcile([event(amount='+01.0'),event(amount='1.00')]),
             {'balances':{'客户':'1.00'},'applied':1,'duplicates':1}))
        check('negative-zero', lambda: eq(reconcile([event(amount='-0.00')])['balances'], {'客户':'0.00'}))
        huge='9'*80
        check('80-digit-exactness', lambda: eq(reconcile([event(amount=huge+'.99'), event('b',amount='0.01')])['balances'], {'客户':'1'+'0'*80+'.00'}))
        check('conflicting-account', lambda: raises(ValueError,lambda:reconcile([event(),event(account='别的') ])))
        check('conflicting-value', lambda: raises(ValueError,lambda:reconcile([event(),event(amount='1')])))
        check('ordered-keys', lambda: eq(list(reconcile([event('a','z'),event('b','a')])['balances']), ['a','z']))
        check('preserve-space-id', lambda: eq(reconcile([event('a',' a'),event('b','a')])['applied'],2))
        for value in [None, (), {}, 'x', 1]:
            check('list-type-'+repr(value), lambda v=value: raises(TypeError,lambda:reconcile(v)))
        for key,value in [('id',None),('account',1),('amount',1),('amount',True)]:
            check('field-type-'+key+repr(value),lambda k=key,v=value:raises(TypeError,lambda:reconcile([{**event(),k:v}])))
        for key in ['id','account','amount']:
            check('missing-'+key,lambda k=key:raises(ValueError,lambda:reconcile([{a:b for a,b in event().items() if a!=k}])))
        for value in ['', ' 1','1 ','1e2','NaN','Infinity','1.','1.001','.1','１.０','١','--1']:
            check('invalid-amount-'+repr(value),lambda v=value:raises(ValueError,lambda:reconcile([event(amount=v)])))
        for value in ['0','-1','+2.5','0001.20']:
            check('valid-amount-'+value,lambda v=value:eq(reconcile([event(amount=v)])['applied'],1))
        original=[event(),event('b',amount='-0.10')];before=copy.deepcopy(original)
        check('no-mutation',lambda:(reconcile(original),eq(original,before)))
        check('non-dict',lambda:raises(TypeError,lambda:reconcile([None])))
        check('empty-id',lambda:raises(ValueError,lambda:reconcile([event(i='')])))
    else:
        try:
            Inventory=importlib.import_module('warehouse').Inventory
        except Exception as exc:
            return {'passed':0,'total':1,'cases':[{'name':'import','passed':False,'error':str(exc)}]}

        def fresh(fn):
            with tempfile.TemporaryDirectory() as td:
                db=str(Path(td)/'inventory.sqlite')
                return fn(Inventory(db),db)

        def basic(w,db):
            w.restock('中文',10,'r');w.restock('中文',10,'r')
            w.place('o',{'中文':3});w.place('o',{'中文':3})
            eq(w.get_order('o'),{'state':'open','items':{'中文':3}})
            eq(Inventory(db).snapshot()['stock'],{'中文':7})
            w.cancel('o');w.cancel('o');eq(w.snapshot()['stock']['中文'],10)
            w.place('o',{'中文':3});eq(w.snapshot()['stock']['中文'],10)
        check('persist-idempotency-cancel',lambda:fresh(basic))

        def atomic(w,db):
            w.restock('a',3,'r');before=w.snapshot()
            raises(ValueError,lambda:w.place('bad',{'a':1,'missing':1}));eq(w.snapshot(),before)
            w.place('ok',{'a':3});eq(w.snapshot()['stock']['a'],0)
            w.fulfill('ok');w.fulfill('ok');raises(ValueError,lambda:w.cancel('ok'))
            eq(w.snapshot()['stock']['a'],0)
        check('atomic-failure-full-stock-fulfill',lambda:fresh(atomic))

        def conflicts(w,db):
            w.restock('a',5,'r');before=w.snapshot()
            raises(ValueError,lambda:w.restock('a',6,'r'));eq(w.snapshot(),before)
            w.place('x',{'a':1});before=w.snapshot()
            raises(ValueError,lambda:w.place('x',{'a':2}));eq(w.snapshot(),before)
            for method in [w.cancel,w.fulfill,w.get_order]:raises(KeyError,lambda m=method:m('absent'))
        check('conflicts-and-missing',lambda:fresh(conflicts))

        def defensive(w,db):
            w.restock('a',5,'r');items={'a':2};w.place('o',items);items['a']=900
            returned=w.get_order('o');returned['items']['a']=100
            state=w.snapshot();state['stock']['a']=100
            eq(w.get_order('o')['items'],{'a':2});eq(w.snapshot()['stock']['a'],3)
        check('input-return-aliasing',lambda:fresh(defensive))

        for qty in [True,1.5,'1',None,0,-1]:
            kind=TypeError if qty in [True,1.5,'1',None] else ValueError
            check('quantity-'+repr(qty),lambda q=qty,k=kind:fresh(lambda w,d:raises(k,lambda:w.restock('a',q,'r'))))
        for items,kind in [(None,TypeError),([],TypeError),({},ValueError),({'a':True},TypeError),({'a':0},ValueError),({'':1},ValueError)]:
            check('items-'+repr(items),lambda v=items,k=kind:fresh(lambda w,d:raises(k,lambda:w.place('o',v))))

        def concurrency(w,db):
            w.restock('a',1,'r')
            def place(i):
                try:Inventory(db).place('o'+str(i),{'a':1});return 'ok'
                except ValueError:return 'short'
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                outcomes=list(pool.map(place,[1,2]))
            eq(sorted(outcomes),['ok','short']);eq(w.snapshot()['stock']['a'],0)
        check('concurrent-no-oversell',lambda:fresh(concurrency))

        def cli(w,db):
            w.restock('a',4,'r')
            proc=subprocess.run([sys.executable,'-m','warehouse',db,'snapshot'],cwd=workspace,capture_output=True,text=True,encoding='utf-8',timeout=15)
            eq(proc.returncode,0);eq(json.loads(proc.stdout),w.snapshot())
        check('cli-json',lambda:fresh(cli))
        if case=='revision':
            def reservation(w,db):
                w.restock('a',10,'r');w.reserve('h',{'a':3},10)
                eq(w.get_reservation('h'),{'state':'held','items':{'a':3},'expires_at':10,'order_id':None})
                w.reserve('h',{'a':3},10.0);eq(w.snapshot()['stock']['a'],7)
                w.commit('h','o',9);w.commit('h','o',100)
                eq(w.snapshot()['stock']['a'],7);eq(w.get_order('o')['items'],{'a':3})
                eq(Inventory(db).get_reservation('h')['state'],'committed')
                eq(w.expire(100),[]);w.cancel('o');eq(w.snapshot()['stock']['a'],10)
            check('reservation-commit-persist-cancel',lambda:fresh(reservation))

            def expiration(w,db):
                w.restock('a',8,'r');w.reserve('z',{'a':2},10);w.reserve('a',{'a':1},10);w.reserve('future',{'a':1},11)
                raises(ValueError,lambda:w.commit('z','o',10));eq(w.snapshot()['stock']['a'],4)
                eq(w.expire(10),['a','z']);eq(w.snapshot()['stock']['a'],7)
                eq(w.expire(10),[]);eq(w.get_reservation('z')['state'],'expired')
                w.reserve('z',{'a':2},10);eq(w.snapshot()['stock']['a'],7)
                raises(ValueError,lambda:w.commit('z','late',9))
            check('expiry-boundary-and-idempotency',lambda:fresh(expiration))

            def reservation_failure(w,db):
                w.restock('a',10,'r');w.place('taken',{'a':1});w.reserve('h',{'a':1},10);before=w.snapshot()
                raises(ValueError,lambda:w.commit('h','taken',1));eq(w.snapshot(),before);eq(w.get_reservation('h')['state'],'held')
                raises(ValueError,lambda:w.reserve('bad',{'a':1,'missing':1},10));eq(w.snapshot(),before)
                raises(ValueError,lambda:w.reserve('h',{'a':2},10));eq(w.snapshot(),before)
                w.commit('h','new',1);raises(ValueError,lambda:w.commit('h','different',1))
                raises(KeyError,lambda:w.get_reservation('absent'))
            check('reservation-atomic-conflicts',lambda:fresh(reservation_failure))
            for value,kind in [(True,TypeError),('10',TypeError),(float('nan'),ValueError),(float('inf'),ValueError)]:
                check('reservation-time-'+repr(value),lambda v=value,k=kind:fresh(lambda w,d:raises(k,lambda:w.reserve('h',{'a':1},v))))

            def migration():
                path=Path(workspace).parent/'existing.sqlite'
                assert path.is_file(),'caller seeded V1 database missing'
                w=Inventory(str(path));eq(w.get_order('seed-order'),{'state':'open','items':{'seed':2}})
                eq(w.snapshot()['stock']['seed'],5);w.restock('seed',7,'seed-restock');eq(w.snapshot()['stock']['seed'],5)
                w.reserve('migrate',{'seed':1},10);w.commit('migrate','migrated',1);eq(w.snapshot()['stock']['seed'],4)
            check('real-v1-database-migration',migration)

    return {'passed':sum(r['passed'] for r in results),'total':len(results),'cases':results}


if __name__=='__main__':
    print(json.dumps(grade(sys.argv[1],sys.argv[2]),ensure_ascii=False))
