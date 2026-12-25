//! The smallest smart account on OpenZeppelin's library: one rule, given at deployment. Every decision is the
//! library's (`do_check_auth`); nothing here is specific to the seller policy.
//!
//! For the tests and the testnet demo. A wallet for real money also needs an owner rule to change things with.
#![no_std]
use soroban_sdk::{
    auth::{Context, CustomAccountInterface},
    contract, contractimpl,
    crypto::Hash,
    Address, BytesN, Env, Map, String, Val, Vec,
};
// `SmartAccount`'s generated methods name these types.
#[allow(unused_imports)]
use stellar_accounts::smart_account::{
    self, AuthDigestPreimage, AuthPayload, ContextRule, ContextRuleType, Signer, SmartAccount, SmartAccountError,
};

#[contract]
pub struct DemoWallet;

#[contractimpl]
impl DemoWallet {
    pub fn __constructor(e: &Env, covers: ContextRuleType, signers: Vec<Signer>, policies: Map<Address, Val>) {
        smart_account::add_context_rule(e, &covers, &String::from_str(e, "agent"), None, &signers, &policies);
    }
}

#[contractimpl]
impl CustomAccountInterface for DemoWallet {
    type Error = SmartAccountError;
    type Signature = AuthPayload;

    fn __check_auth(e: Env, payload: Hash<32>, sig: AuthPayload, contexts: Vec<Context>) -> Result<(), Self::Error> {
        smart_account::do_check_auth(&e, &payload, &sig, &contexts)
    }
}

#[contractimpl(contracttrait)]
impl SmartAccount for DemoWallet {}
