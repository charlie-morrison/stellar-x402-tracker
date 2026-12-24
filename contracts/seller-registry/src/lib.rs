//! Seller registry: the tracker's seller checks, kept on chain so that other contracts can read them.
//!
//! One publisher writes, anyone reads. The registry cannot check the numbers itself (a contract cannot read Horizon),
//! so a reader trusts the publisher; `seller.py` lets anyone repeat a check. What the contract does refuse is a
//! record that contradicts itself, comes from the future, or is older than the one it would replace.
#![no_std]
use seller_check::SellerCheck;
use soroban_sdk::{
    contract, contracterror, contractevent, contractimpl, contracttype, panic_with_error, Address, Env, String, Vec,
};

#[cfg(test)]
mod test;

/// Checks in one `publish` call.
pub const MAX_BATCH: u32 = 20;
const DAY: u32 = 17_280; // ledgers, at about 5 s each
const KEEP: u32 = 90 * DAY;

#[contracterror]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u32)]
pub enum RegistryError {
    /// `publish` got no checks or more than `MAX_BATCH`.
    BadBatch = 1,
    /// The parts do not add up to `settled`, or there are more independent payers than independent payments
    /// (or payments without a payer).
    BadCounts = 2,
    /// `checked_at` is later than the ledger's clock.
    FromTheFuture = 3,
    /// The registry already has a newer check of this seller.
    Older = 4,
}

#[contracttype]
enum Key {
    Publisher,
    Source,
    Check(Address),
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Published {
    #[topic]
    pub seller: Address,
    pub check: SellerCheck,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PublisherChanged {
    #[topic]
    pub publisher: Address,
}

#[contract]
pub struct SellerRegistry;

#[contractimpl]
impl SellerRegistry {
    /// `source` names the network the checks were measured on, for example `stellar:pubnet`. It can differ from the
    /// network the registry is deployed on, and it never changes.
    pub fn __constructor(e: Env, publisher: Address, source: String) {
        e.storage().instance().set(&Key::Publisher, &publisher);
        e.storage().instance().set(&Key::Source, &source);
    }

    /// Stores each check in place of the seller's last one. All or nothing: one bad check fails the whole call.
    pub fn publish(e: Env, checks: Vec<SellerCheck>) {
        Self::publisher(e.clone()).require_auth();
        if checks.is_empty() || checks.len() > MAX_BATCH {
            panic_with_error!(&e, RegistryError::BadBatch);
        }
        for check in checks {
            validate(&e, &check);
            let key = Key::Check(check.seller.clone());
            e.storage().persistent().set(&key, &check);
            e.storage().persistent().extend_ttl(&key, KEEP - DAY, KEEP);
            Published { seller: check.seller.clone(), check }.publish(&e);
        }
        e.storage().instance().extend_ttl(KEEP - DAY, KEEP);
    }

    pub fn get_check(e: Env, seller: Address) -> Option<SellerCheck> {
        e.storage().persistent().get(&Key::Check(seller))
    }

    pub fn publisher(e: Env) -> Address {
        e.storage().instance().get(&Key::Publisher).unwrap()
    }

    pub fn source(e: Env) -> String {
        e.storage().instance().get(&Key::Source).unwrap()
    }

    /// Hands the registry over. Both sides sign, so it cannot be handed to an address nobody controls.
    pub fn set_publisher(e: Env, new_publisher: Address) {
        Self::publisher(e.clone()).require_auth();
        new_publisher.require_auth();
        e.storage().instance().set(&Key::Publisher, &new_publisher);
        PublisherChanged { publisher: new_publisher }.publish(&e);
    }
}

fn validate(e: &Env, c: &SellerCheck) {
    let sum = u64::from(c.independent) + u64::from(c.linked) + u64::from(c.not_known);
    if sum != u64::from(c.settled)
        || c.independent_payers > c.independent
        || (c.independent_payers == 0) != (c.independent == 0)
    {
        panic_with_error!(e, RegistryError::BadCounts);
    }
    if c.checked_at > e.ledger().timestamp() {
        panic_with_error!(e, RegistryError::FromTheFuture);
    }
    let last: Option<SellerCheck> = e.storage().persistent().get(&Key::Check(c.seller.clone()));
    if last.is_some_and(|l| l.checked_at > c.checked_at) {
        panic_with_error!(e, RegistryError::Older);
    }
}
