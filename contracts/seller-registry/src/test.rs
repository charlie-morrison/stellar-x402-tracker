extern crate std;
use super::*;
use core::slice::from_ref;
use soroban_sdk::{
    testutils::{Address as _, Events as _, Ledger as _, MockAuth, MockAuthInvoke},
    vec, Error, IntoVal,
};

const NOW: u64 = 1_798_000_000;

fn setup() -> (Env, SellerRegistryClient<'static>, Address) {
    let e = Env::default();
    e.ledger().set_timestamp(NOW);
    let publisher = Address::generate(&e);
    let id = e.register(SellerRegistry, (publisher.clone(), String::from_str(&e, "stellar:pubnet")));
    (e.clone(), SellerRegistryClient::new(&e, &id), publisher)
}

fn check(e: &Env) -> SellerCheck {
    SellerCheck {
        seller: Address::generate(e),
        settled: 330,
        independent: 322,
        linked: 8,
        not_known: 0,
        independent_payers: 3,
        checked_at: NOW - 60,
    }
}

fn refused(e: &Env, r: &SellerRegistryClient, c: SellerCheck) -> Error {
    let seller = c.seller.clone();
    let before = r.get_check(&seller);
    let err = r.try_publish(&vec![e, c]).unwrap_err().unwrap();
    assert_eq!(r.get_check(&seller), before); // a refused check leaves no trace
    err
}

#[test]
fn stores_and_returns_a_check() {
    let (e, r, publisher) = setup();
    e.mock_all_auths();
    let (a, b) = (check(&e), check(&e));
    assert_eq!(r.get_check(&a.seller), None);
    r.publish(&vec![&e, a.clone(), b.clone()]);
    assert_eq!(e.events().all().events().len(), 2);
    assert_eq!(r.get_check(&a.seller), Some(a));
    assert_eq!(r.get_check(&b.seller), Some(b));
    assert_eq!(r.publisher(), publisher);
    assert_eq!(r.source(), String::from_str(&e, "stellar:pubnet"));
}

#[test]
fn only_the_publisher_writes() {
    let (e, r, _) = setup();
    let (stranger, checks) = (Address::generate(&e), vec![&e, check(&e)]);
    let invoke = MockAuthInvoke {
        contract: &r.address,
        fn_name: "publish",
        args: (checks.clone(),).into_val(&e),
        sub_invokes: &[],
    };
    assert!(r.mock_auths(&[MockAuth { address: &stranger, invoke: &invoke }]).try_publish(&checks).is_err());
    assert_eq!(r.get_check(&checks.get_unchecked(0).seller), None);
}

#[test]
fn refuses_counts_that_do_not_add_up() {
    let (e, r, _) = setup();
    e.mock_all_auths();
    let ok = check(&e);
    for bad in [
        SellerCheck { settled: 331, ..ok.clone() },
        SellerCheck { not_known: 1, ..ok.clone() },
        SellerCheck { independent_payers: 323, ..ok.clone() },
        SellerCheck { independent_payers: 0, ..ok.clone() },
        SellerCheck { independent: 0, linked: 330, ..ok.clone() },
        // would add up if the sum wrapped at 2^32
        SellerCheck { settled: 1, independent: 1, linked: u32::MAX, not_known: 1, independent_payers: 1, ..ok.clone() },
    ] {
        assert_eq!(refused(&e, &r, bad), RegistryError::BadCounts.into());
    }
    r.publish(&vec![&e, SellerCheck { settled: 0, independent: 0, linked: 0, independent_payers: 0, ..ok }]);
}

#[test]
fn refuses_future_and_older_checks() {
    let (e, r, _) = setup();
    e.mock_all_auths();
    let ok = check(&e);
    assert_eq!(refused(&e, &r, SellerCheck { checked_at: NOW + 1, ..ok.clone() }), RegistryError::FromTheFuture.into());
    r.publish(&vec![&e, SellerCheck { checked_at: NOW, ..ok.clone() }]);
    assert_eq!(refused(&e, &r, ok.clone()), RegistryError::Older.into());
    r.publish(&vec![&e, SellerCheck { checked_at: NOW, settled: 331, linked: 9, ..ok.clone() }]); // same time: a correction
    assert_eq!(r.get_check(&ok.seller).unwrap().settled, 331);
}

#[test]
fn one_bad_check_fails_the_whole_batch() {
    let (e, r, _) = setup();
    e.mock_all_auths();
    let (good, bad) = (check(&e), SellerCheck { settled: 1, ..check(&e) });
    assert!(r.try_publish(&vec![&e, good.clone(), bad]).is_err());
    assert_eq!(r.get_check(&good.seller), None);
}

#[test]
fn batch_size_is_limited() {
    let (e, r, _) = setup();
    e.mock_all_auths();
    let n = |n: u32| Vec::from_iter(&e, (0..n).map(|_| check(&e)));
    assert_eq!(r.try_publish(&n(0)).unwrap_err().unwrap(), RegistryError::BadBatch.into());
    assert_eq!(r.try_publish(&n(MAX_BATCH + 1)).unwrap_err().unwrap(), RegistryError::BadBatch.into());
    r.publish(&n(MAX_BATCH));
}

#[test]
fn handing_over_needs_both_signatures() {
    let (e, r, old) = setup();
    let new = Address::generate(&e);
    let args = (new.clone(),).into_val(&e);
    let invoke = MockAuthInvoke { contract: &r.address, fn_name: "set_publisher", args, sub_invokes: &[] };
    let (by_old, by_new) = (MockAuth { address: &old, invoke: &invoke }, MockAuth { address: &new, invoke: &invoke });
    assert!(r.mock_auths(from_ref(&by_old)).try_set_publisher(&new).is_err());
    assert!(r.mock_auths(from_ref(&by_new)).try_set_publisher(&new).is_err());
    assert_eq!(r.publisher(), old);
    r.mock_auths(&[by_old, by_new]).set_publisher(&new);
    assert_eq!(r.publisher(), new);
}
