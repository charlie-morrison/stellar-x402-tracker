//! The policy on a real OpenZeppelin smart account: the account's own `__check_auth` decides every payment here.
use seller_check::SellerCheck;
use seller_policy::{SellerPolicy, SellerPolicyClient, SellerPolicyError, SellerPolicyParams};
use seller_registry::{SellerRegistry, SellerRegistryClient};
use soroban_sdk::{
    auth::{Context, ContractContext, CustomAccountInterface},
    contract, contractimpl,
    crypto::Hash,
    map, symbol_short,
    testutils::{Address as _, BytesN as _, Ledger as _},
    vec, Address, Bytes, BytesN, Env, Error, IntoVal, Map, String, Symbol, Val, Vec,
};
use stellar_accounts::smart_account::{
    self, AuthDigestPreimage, AuthPayload, ContextRule, ContextRuleType, Signer, SmartAccount, SmartAccountError,
};

const NOW: u64 = 1_798_000_000;
const DAY: u64 = 86_400;

#[contract]
struct Wallet;

#[contractimpl]
impl Wallet {
    pub fn __constructor(e: &Env, covers: ContextRuleType, signers: Vec<Signer>, policies: Map<Address, Val>) {
        smart_account::add_context_rule(e, &covers, &String::from_str(e, "agent"), None, &signers, &policies);
    }
}

#[contractimpl]
impl CustomAccountInterface for Wallet {
    type Error = SmartAccountError;
    type Signature = AuthPayload;
    fn __check_auth(e: Env, payload: Hash<32>, sig: AuthPayload, contexts: Vec<Context>) -> Result<(), Self::Error> {
        smart_account::do_check_auth(&e, &payload, &sig, &contexts)
    }
}

#[contractimpl(contracttrait)]
impl SmartAccount for Wallet {}

struct World {
    e: Env,
    registry: SellerRegistryClient<'static>,
    policy: SellerPolicyClient<'static>,
    wallet: Address,
    token: Address,
    agent: Signer,
}

fn world() -> World {
    let e = Env::default();
    e.ledger().set_timestamp(NOW);
    e.mock_all_auths_allowing_non_root_auth();
    let registry = e.register(SellerRegistry, (Address::generate(&e), String::from_str(&e, "stellar:pubnet")));
    let policy = e.register(SellerPolicy, ());
    let token = Address::generate(&e);
    let agent = Signer::Delegated(Address::generate(&e));
    let params = SellerPolicyParams { registry: registry.clone(), min_independent_payers: 2, max_age_secs: 7 * DAY };
    let wallet = e.register(
        Wallet,
        (
            ContextRuleType::CallContract(token.clone()),
            vec![&e, agent.clone()],
            map![&e, (policy.clone(), IntoVal::<Env, Val>::into_val(&params, &e))],
        ),
    );
    World {
        registry: SellerRegistryClient::new(&e, &registry),
        policy: SellerPolicyClient::new(&e, &policy),
        wallet,
        token,
        agent,
        e,
    }
}

impl World {
    /// Publishes a check of a new seller and returns its address.
    fn seller(&self, independent_payers: u32, linked: u32, age: u64) -> Address {
        let seller = Address::generate(&self.e);
        self.registry.publish(&vec![
            &self.e,
            SellerCheck {
                seller: seller.clone(),
                settled: independent_payers * 10 + linked,
                independent: independent_payers * 10,
                linked,
                not_known: 0,
                independent_payers,
                checked_at: NOW - age,
            },
        ]);
        seller
    }

    fn call(&self, fn_name: &str, args: Vec<Val>, signers: Map<Signer, Bytes>) -> Result<(), Error> {
        let context = Context::Contract(ContractContext {
            contract: self.token.clone(),
            fn_name: Symbol::new(&self.e, fn_name),
            args,
        });
        let payload = AuthPayload { signers, context_rule_ids: vec![&self.e, 0] };
        self.e
            .try_invoke_contract_check_auth::<Error>(
                &self.wallet,
                &BytesN::random(&self.e),
                payload.into_val(&self.e),
                &vec![&self.e, context],
            )
            .map_err(|r| r.unwrap())
    }

    fn signed(&self) -> Map<Signer, Bytes> {
        map![&self.e, (self.agent.clone(), Bytes::new(&self.e))]
    }

    fn pay(&self, to: &Address) -> Result<(), Error> {
        self.call("transfer", (&self.wallet, to, 80_000_i128).into_val(&self.e), self.signed())
    }

    fn rule(&self, covers: ContextRuleType) -> ContextRule {
        ContextRule {
            id: 7,
            context_type: covers,
            name: String::from_str(&self.e, "other"),
            signers: vec![&self.e, self.agent.clone()],
            signer_ids: vec![&self.e, 0],
            policies: vec![&self.e, self.policy.address.clone()],
            policy_ids: vec![&self.e, 0],
            valid_until: None,
        }
    }
}

#[test]
fn pays_a_seller_with_independent_payers() {
    let w = world();
    let seller = w.seller(3, 8, 60);
    assert_eq!(w.pay(&seller), Ok(()));
    assert_eq!(w.policy.try_would_pay(&0, &w.wallet, &seller), Ok(Ok(())));
}

#[test]
fn refuses_a_seller_that_pays_itself() {
    let w = world();
    let seller = w.seller(0, 101, 60);
    assert_eq!(w.pay(&seller), Err(SellerPolicyError::TooFewIndependentPayers.into()));
    assert_eq!(w.policy.try_would_pay(&0, &w.wallet, &seller), Err(Ok(SellerPolicyError::TooFewIndependentPayers)));
}

#[test]
fn the_minimum_is_inclusive() {
    let w = world();
    assert_eq!(w.pay(&w.seller(2, 0, 60)), Ok(()));
    assert_eq!(w.pay(&w.seller(1, 0, 60)), Err(SellerPolicyError::TooFewIndependentPayers.into()));
}

#[test]
fn refuses_an_unchecked_seller() {
    let w = world();
    assert_eq!(w.pay(&Address::generate(&w.e)), Err(SellerPolicyError::SellerNotChecked.into()));
}

#[test]
fn refuses_a_stale_check() {
    let w = world();
    assert_eq!(w.pay(&w.seller(3, 0, 7 * DAY)), Ok(()));
    let seller = w.seller(3, 0, 7 * DAY);
    w.e.ledger().set_timestamp(NOW + 1);
    assert_eq!(w.pay(&seller), Err(SellerPolicyError::CheckTooOld.into()));
}

#[test]
fn a_new_check_changes_the_answer() {
    let w = world();
    let seller = w.seller(3, 0, DAY);
    assert_eq!(w.pay(&seller), Ok(()));
    w.registry.publish(&vec![
        &w.e,
        SellerCheck {
            seller: seller.clone(),
            settled: 30,
            independent: 10,
            linked: 20,
            not_known: 0,
            independent_payers: 1,
            checked_at: NOW,
        },
    ]);
    assert_eq!(w.pay(&seller), Err(SellerPolicyError::TooFewIndependentPayers.into()));
}

#[test]
fn covers_only_plain_transfers() {
    let w = world();
    let seller = w.seller(3, 0, 60);
    let args: Vec<Val> = (&w.wallet, &seller, 80_000_i128).into_val(&w.e);
    let not_allowed = Err(SellerPolicyError::NotAllowed.into());
    assert_eq!(w.call("approve", args.clone(), w.signed()), not_allowed);
    assert_eq!(w.call("transfer", args.slice(0..2), w.signed()), not_allowed);
    assert_eq!(w.call("transfer", (&w.wallet, 5_u32, 80_000_i128).into_val(&w.e), w.signed()), not_allowed);
}

#[test]
fn needs_a_signature() {
    let w = world();
    let seller = w.seller(3, 0, 60);
    let args = (&w.wallet, &seller, 80_000_i128).into_val(&w.e);
    assert_eq!(w.call("transfer", args, map![&w.e]), Err(SellerPolicyError::NotAllowed.into()));
}

#[test]
fn install_checks_its_parameters() {
    let w = world();
    let other = Address::generate(&w.e);
    let rule = w.rule(ContextRuleType::CallContract(w.token.clone()));
    let ok = SellerPolicyParams { registry: w.registry.address.clone(), min_independent_payers: 1, max_age_secs: 1 };
    let install = |p: &SellerPolicyParams, r: &ContextRule| w.policy.try_install(p, r, &other).map_err(|e| e.unwrap());
    for bad in [
        SellerPolicyParams { min_independent_payers: 0, ..ok.clone() },
        SellerPolicyParams { max_age_secs: 0, ..ok.clone() },
    ] {
        assert_eq!(install(&bad, &rule), Err(SellerPolicyError::BadParams.into()));
    }
    let any_call = w.rule(ContextRuleType::Default);
    assert_eq!(install(&ok, &any_call), Err(SellerPolicyError::OnlyCallContractAllowed.into()));
    assert!(install(&ok, &rule).is_ok());
    assert_eq!(install(&ok, &rule), Err(SellerPolicyError::AlreadyInstalled.into()));
    assert_eq!(w.policy.get_seller_policy(&7, &other), ok);
}

#[test]
fn uninstall_removes_the_parameters() {
    let w = world();
    let rule = w.rule(ContextRuleType::CallContract(w.token.clone()));
    let gone = Err(SellerPolicyError::NotInstalled.into());
    assert_eq!(w.policy.try_uninstall(&rule, &w.wallet).map_err(|e| e.unwrap()).map(|_| ()), gone);
    let first = ContextRule { id: 0, ..rule };
    w.policy.uninstall(&first, &w.wallet);
    assert_eq!(w.policy.try_uninstall(&first, &w.wallet).map_err(|e| e.unwrap()).map(|_| ()), gone);
    // a rule whose policy lost its parameters pays nobody
    assert_eq!(w.pay(&w.seller(3, 0, 60)), Err(SellerPolicyError::NotInstalled.into()));
}

#[test]
fn only_the_account_itself_may_use_its_slot() {
    let w = world();
    w.e.set_auths(&[]);
    let rule = w.rule(ContextRuleType::CallContract(w.token.clone()));
    let p = SellerPolicyParams { registry: w.registry.address.clone(), min_independent_payers: 1, max_age_secs: 1 };
    let args = (&w.wallet, &w.wallet, 1_i128).into_val(&w.e);
    let context =
        Context::Contract(ContractContext { contract: w.token.clone(), fn_name: symbol_short!("transfer"), args });
    assert!(w.policy.try_install(&p, &rule, &w.wallet).is_err());
    assert!(w.policy.try_uninstall(&ContextRule { id: 0, ..rule.clone() }, &w.wallet).is_err());
    assert!(w.policy.try_enforce(&context, &vec![&w.e, w.agent.clone()], &rule, &w.wallet).is_err());
}
