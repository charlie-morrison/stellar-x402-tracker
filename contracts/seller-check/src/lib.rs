//! What a seller registry stores about one x402 seller, and how other contracts read it.
#![no_std]
use soroban_sdk::{contractclient, contracttype, Address, Env};

/// The result of one `seller.py` run. All counts are payments whose fee a known x402 facilitator paid.
///
/// A payer is *independent* when both accounts' creators are known and neither account created the other, nor did
/// one account create both. A payer whose creator could not be read is `not_known`, never independent.
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SellerCheck {
    pub seller: Address,
    /// All settled payments: `independent + linked + not_known`.
    pub settled: u32,
    pub independent: u32,
    pub linked: u32,
    pub not_known: u32,
    /// How many different payers made the independent payments.
    pub independent_payers: u32,
    /// When the check was made, in seconds since the epoch.
    pub checked_at: u64,
}

/// Any contract with this function can serve as a registry.
#[contractclient(name = "RegistryClient")]
pub trait Registry {
    /// The last published check of `seller`, or `None` if it was never checked.
    fn get_check(e: Env, seller: Address) -> Option<SellerCheck>;
}
