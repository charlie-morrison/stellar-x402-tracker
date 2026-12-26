export interface SellerCheck {
  seller: string;
  settled: number;
  independent: number;
  linked: number;
  not_known: number;
  independent_payers: number;
  /** seconds since the epoch; a bigint when it comes from the registry contract */
  checked_at: number | bigint;
}
export interface SellerDecision {
  seller: string;
  pay: boolean;
  /** null when it may pay; else SellerNotChecked, CheckTooOld, TooFewIndependentPayers or "NoAnswer: ..." */
  reason: string | null;
  source: "registry" | "live";
  check: SellerCheck | null;
}
export interface CheckOptions {
  /** default 2 */
  minIndependentPayers?: number;
  /** default 7 days */
  maxAgeSecs?: number;
  /** ask the registry contract first; default true */
  registry?: boolean;
  /** read Horizon when the registry has no fresh check; default true */
  live?: boolean;
  /** the three below replace the network and the clock, for tests or your own RPC */
  call?: (method: string, params: object) => Promise<any>;
  getJSON?: (url: string) => Promise<any>;
  now?: () => number;
}
export interface GuardOptions extends CheckOptions {
  /** networks whose payments are judged; default ["stellar:pubnet"] */
  networks?: string[];
  /** payments on any other network; default "refuse" */
  otherNetworks?: "refuse" | "allow";
  /** how long a decision is kept; default 3600 */
  cacheSecs?: number;
  onDecision?: (decision: SellerDecision & { at: number }) => void;
}
export function judge(check: Pick<SellerCheck, "independent_payers" | "checked_at"> | null, minIndependentPayers: number,
  maxAgeSecs: number, nowSecs: number): string | null;
export function checkSeller(address: string, options?: CheckOptions): Promise<SellerDecision>;
export function explain(decision: SellerDecision): string;
/** for `client.onBeforePaymentCreation(...)` of @x402/core */
export function sellerGuard(options?: GuardOptions): (context: { selectedRequirements: { network: string; payTo: string } }) =>
  Promise<void | { abort: true; reason: string }>;
