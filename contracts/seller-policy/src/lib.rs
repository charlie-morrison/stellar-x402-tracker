//! Seller policy: a wallet rule that lets an agent pay a seller only if enough independent payers already do.
//!
//! Attach it to a rule of an OpenZeppelin smart account that covers calls to one token contract. For every
//! `transfer` the rule signs, the policy reads the payee's last check from a seller registry and refuses the payment
//! when there is none, when it is too old, or when too few independent payers stand behind it.
//!
//! It limits who gets paid, not how much: use it next to a spending limit. It asks for at least one of the rule's
//! signers; for more, add a threshold policy.
#![no_std]
use seller_check::RegistryClient;
use soroban_sdk::{
    auth::{Context, ContractContext},
    contract, contracterror, contractevent, contractimpl, contracttype, panic_with_error, symbol_short, Address, Env,
    TryFromVal, Vec,
};
use stellar_accounts::{
    policies::Policy,
    smart_account::{ContextRule, ContextRuleType, Signer},
};

const DAY: u32 = 17_280; // ledgers, at about 5 s each
const KEEP: u32 = 90 * DAY;

#[contracterror]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u32)]
pub enum SellerPolicyError {
    /// No signer of the rule signed, or the call is not a plain `transfer(from, to, amount)`.
    NotAllowed = 1,
    /// The registry has no check of this seller.
    SellerNotChecked = 2,
    /// The last check is older than `max_age_secs`.
    CheckTooOld = 3,
    /// Fewer than `min_independent_payers` independent payers.
    TooFewIndependentPayers = 4,
    /// The policy is not installed on this rule.
    NotInstalled = 5,
    /// It already is.
    AlreadyInstalled = 6,
    /// `min_independent_payers` or `max_age_secs` is 0: such a policy would check nothing or refuse everything.
    BadParams = 7,
    /// The rule must cover calls to one contract, the token.
    OnlyCallContractAllowed = 8,
}

/// What the wallet's owner chooses when adding the policy.
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SellerPolicyParams {
    pub registry: Address,
    pub min_independent_payers: u32,
    pub max_age_secs: u64,
}

#[contracttype]
enum Key {
    Params(Address, u32), // smart account, rule id
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SellerPolicyInstalled {
    #[topic]
    pub smart_account: Address,
    pub context_rule_id: u32,
    pub params: SellerPolicyParams,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SellerPolicyUninstalled {
    #[topic]
    pub smart_account: Address,
    pub context_rule_id: u32,
}

/// A payment the policy let through, with the numbers it was decided on.
#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SellerAccepted {
    #[topic]
    pub smart_account: Address,
    #[topic]
    pub seller: Address,
    pub context_rule_id: u32,
    pub independent_payers: u32,
    pub checked_at: u64,
}

#[contract]
pub struct SellerPolicy;

#[contractimpl]
impl Policy for SellerPolicy {
    type AccountParams = SellerPolicyParams;

    fn enforce(
        e: &Env,
        context: Context,
        authenticated_signers: Vec<Signer>,
        context_rule: ContextRule,
        smart_account: Address,
    ) {
        smart_account.require_auth();
        let params = params(e, &smart_account, context_rule.id);
        if authenticated_signers.is_empty() {
            panic_with_error!(e, SellerPolicyError::NotAllowed);
        }
        let Some(seller) = payee(e, &context) else { panic_with_error!(e, SellerPolicyError::NotAllowed) };
        let independent_payers;
        let checked_at;
        match judge(e, &params, &seller) {
            Ok(v) => (independent_payers, checked_at) = v,
            Err(why) => panic_with_error!(e, why),
        }
        SellerAccepted { smart_account, seller, context_rule_id: context_rule.id, independent_payers, checked_at }
            .publish(e);
    }

    fn install(e: &Env, install_params: SellerPolicyParams, context_rule: ContextRule, smart_account: Address) {
        smart_account.require_auth();
        if !matches!(context_rule.context_type, ContextRuleType::CallContract(_)) {
            panic_with_error!(e, SellerPolicyError::OnlyCallContractAllowed);
        }
        if install_params.min_independent_payers == 0 || install_params.max_age_secs == 0 {
            panic_with_error!(e, SellerPolicyError::BadParams);
        }
        let key = Key::Params(smart_account.clone(), context_rule.id);
        if e.storage().persistent().has(&key) {
            panic_with_error!(e, SellerPolicyError::AlreadyInstalled);
        }
        e.storage().persistent().set(&key, &install_params);
        SellerPolicyInstalled { smart_account, context_rule_id: context_rule.id, params: install_params }.publish(e);
    }

    fn uninstall(e: &Env, context_rule: ContextRule, smart_account: Address) {
        smart_account.require_auth();
        let key = Key::Params(smart_account.clone(), context_rule.id);
        if !e.storage().persistent().has(&key) {
            panic_with_error!(e, SellerPolicyError::NotInstalled);
        }
        e.storage().persistent().remove(&key);
        SellerPolicyUninstalled { smart_account, context_rule_id: context_rule.id }.publish(e);
    }
}

#[contractimpl]
impl SellerPolicy {
    /// The parameters installed on one rule of one smart account.
    pub fn get_seller_policy(e: Env, context_rule_id: u32, smart_account: Address) -> SellerPolicyParams {
        params(&e, &smart_account, context_rule_id)
    }

    /// Would this rule pay `seller` now? For a client to ask before it signs; changes nothing.
    pub fn would_pay(
        e: Env,
        context_rule_id: u32,
        smart_account: Address,
        seller: Address,
    ) -> Result<(), SellerPolicyError> {
        judge(&e, &params(&e, &smart_account, context_rule_id), &seller).map(|_| ())
    }
}

/// (independent payers, time of the check) if `seller` passes, else why not.
fn judge(e: &Env, params: &SellerPolicyParams, seller: &Address) -> Result<(u32, u64), SellerPolicyError> {
    let check =
        RegistryClient::new(e, &params.registry).get_check(seller).ok_or(SellerPolicyError::SellerNotChecked)?;
    if e.ledger().timestamp().saturating_sub(check.checked_at) > params.max_age_secs {
        return Err(SellerPolicyError::CheckTooOld);
    }
    if check.independent_payers < params.min_independent_payers {
        return Err(SellerPolicyError::TooFewIndependentPayers);
    }
    Ok((check.independent_payers, check.checked_at))
}

fn params(e: &Env, smart_account: &Address, rule_id: u32) -> SellerPolicyParams {
    let key = Key::Params(smart_account.clone(), rule_id);
    let Some(p) = e.storage().persistent().get(&key) else { panic_with_error!(e, SellerPolicyError::NotInstalled) };
    e.storage().persistent().extend_ttl(&key, KEEP - DAY, KEEP);
    p
}

/// The `to` of a `transfer(from, to, amount)`. Anything else, a multiplexed address included, has no payee here.
fn payee(e: &Env, context: &Context) -> Option<Address> {
    let Context::Contract(ContractContext { fn_name, args, .. }) = context else { return None };
    if *fn_name != symbol_short!("transfer") || args.len() != 3 {
        return None;
    }
    Address::try_from_val(e, &args.get(1)?).ok()
}
