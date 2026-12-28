"""ABD'de rapor veren şirketin mali tabloları: yirmi yıla yakın geçmiş, her sayının belgesi, ilk açıklanan ve sonradan değişen hâli.

Kaynak SEC'in şirket başına kalem dosyasıdır (sources/sec.kalemler). Kalem adları yıldan yıla ve şirketten şirkete değişir: her kalemin sıralı adayları vardır (KALEM),
belge başına biri seçilir. Dönem, başlangıç ve bitiş gününden bulunur; kaynağın mali yıl alanı verinin değil belgenin yılıdır, kullanılmaz.
Saklanan yalnız eşlenen kalemler ve her değerin belgesidir; ham yanıt saklanmaz.
"""
from __future__ import annotations

import calendar
import csv
import datetime as dt
import functools
import math
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, paths, tr
from ..sources import sec
from . import edgar, wfin

# kalem: (tür, us-gaap adayları, ifrs-full adayları). Tür: a dönem toplamı, b dönem sonu tutarı, p hisse başı, s ortalama pay, n dönem sonu pay sayısı.
# Sıra önceliktir, belgede ilk bulunan alınır; BUYUK'teki kalemlerde ilk birkaçının en büyüğü.
KALEM: Dict[str, Tuple[str, str, str]] = {
    "rev": ("a", "Revenues RevenueFromContractWithCustomerExcludingAssessedTax SalesRevenueNet RevenuesNetOfInterestExpense RegulatedAndUnregulatedOperatingRevenue RevenueFromContractWithCustomerIncludingAssessedTax SalesRevenueGoodsNet SalesRevenueServicesNet "
                 "RealEstateRevenueNet ElectricUtilityRevenue OilAndGasRevenue HealthCareOrganizationRevenue", "Revenue RevenueFromContractsWithCustomers RevenueFromSaleOfGoods"),
    "cogs": ("a", "CostOfRevenue CostOfGoodsAndServicesSold CostOfGoodsSold CostOfServices CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization CostOfGoodsSoldExcludingDepreciationDepletionAndAmortization", "CostOfSales"),
    "gross": ("a", "GrossProfit", "GrossProfit"),
    "rd": ("a", "ResearchAndDevelopmentExpense ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost ResearchAndDevelopmentExpenseSoftwareExcludingAcquiredInProcessCost", "ResearchAndDevelopmentExpense"),
    "sm": ("a", "SellingAndMarketingExpense MarketingExpense SellingExpense MarketingAndAdvertisingExpense", "SalesAndMarketingExpense DistributionCosts SellingExpense"),
    "ga": ("a", "GeneralAndAdministrativeExpense", "AdministrativeExpense GeneralAndAdministrativeExpense"),
    "sga": ("a", "SellingGeneralAndAdministrativeExpense", "SellingGeneralAndAdministrativeExpense"),
    "restr": ("a", "RestructuringCharges RestructuringSettlementAndImpairmentProvisions RestructuringCostsAndAssetImpairmentCharges", "ExpenseOfRestructuringActivities"),
    "imp": ("a", "AssetImpairmentCharges GoodwillImpairmentLoss GoodwillAndIntangibleAssetImpairment", "ImpairmentLossRecognisedInProfitOrLoss"),
    "opex": ("a", "OperatingExpenses", "OperatingExpense"),
    "costs": ("a", "CostsAndExpenses BenefitsLossesAndExpenses", ""),
    "op": ("a", "OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
    "intexp": ("a", "InterestExpense InterestExpenseNonoperating InterestExpenseOperating InterestAndDebtExpense InterestExpenseDebt", "InterestExpense FinanceCosts"),
    "intnet": ("a", "InterestIncomeExpenseNonoperatingNet", ""),
    "intinc": ("a", "InterestAndDividendIncomeOperating InvestmentIncomeInterest InvestmentIncomeInterestAndDividend InvestmentIncomeNet", "FinanceIncome"),
    "nii": ("a", "InterestIncomeExpenseNet InterestIncomeExpenseOperatingNet", ""),
    "nonii": ("a", "NoninterestIncome", ""),
    "nie": ("a", "NoninterestExpense", ""),
    "prov": ("a", "ProvisionForLoanLeaseAndOtherLosses ProvisionForLoanAndLeaseLosses ProvisionForLoanLossesExpensed ProvisionForOtherCreditLosses", ""),
    "prem": ("a", "PremiumsEarnedNet PremiumsEarnedNetPropertyAndCasualty", ""),
    "claims": ("a", "PolicyholderBenefitsAndClaimsIncurredNet LiabilityForUnpaidClaimsAndClaimsAdjustmentExpenseIncurredClaims1", ""),
    "invinc": ("a", "NetInvestmentIncome", ""),
    "othinc": ("a", "NonoperatingIncomeExpense OtherNonoperatingIncomeExpense", ""),
    "pbt": ("a", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "ProfitLossBeforeTax"),
    "pbtd": ("a", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic", ""),
    "pbtf": ("a", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign", ""),
    "tax": ("a", "IncomeTaxExpenseBenefit", "IncomeTaxExpenseContinuingOperations"),
    "disc": ("a", "IncomeLossFromDiscontinuedOperationsNetOfTax IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity", "ProfitLossFromDiscontinuedOperations"),
    "all": ("a", "ProfitLoss", "ProfitLoss"),
    "mi": ("a", "NetIncomeLossAttributableToNoncontrollingInterest", "ProfitLossAttributableToNoncontrollingInterests"),
    "nis": ("a", "NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent"),
    "nic": ("a", "NetIncomeLossAvailableToCommonStockholdersBasic", ""),
    "eps": ("p", "EarningsPerShareDiluted EarningsPerShareBasicAndDiluted", "DilutedEarningsLossPerShare BasicAndDilutedEarningsLossPerShare"),
    "epsb": ("p", "EarningsPerShareBasic EarningsPerShareBasicAndDiluted", "BasicEarningsLossPerShare BasicAndDilutedEarningsLossPerShare"),
    "dps": ("p", "CommonStockDividendsPerShareDeclared CommonStockDividendsPerShareCashPaid", "DividendsRecognisedAsDistributionsToOwnersPerShare DividendsPaidOrdinarySharesPerShare"),
    "nd": ("s", "WeightedAverageNumberOfDilutedSharesOutstanding WeightedAverageNumberOfShareOutstandingBasicAndDiluted", "AdjustedWeightedAverageShares"),
    "nb": ("s", "WeightedAverageNumberOfSharesOutstandingBasic WeightedAverageNumberOfShareOutstandingBasicAndDiluted", "WeightedAverageShares"),
    # bilanço
    "assets": ("b", "Assets", "Assets"),
    "ca": ("b", "AssetsCurrent", "CurrentAssets"),
    "cash": ("b", "CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents"),
    "nakitk": ("b", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", ""),
    "kisk": ("b", "RestrictedCashCurrent RestrictedCashAndCashEquivalentsAtCarryingValue", ""),
    "kisu": ("b", "RestrictedCashNoncurrent RestrictedCashAndCashEquivalentsNoncurrent", ""),
    "due": ("b", "Cash CashAndDueFromBanks", ""),
    "sti": ("b", "ShortTermInvestments MarketableSecuritiesCurrent OtherShortTermInvestments AvailableForSaleSecuritiesDebtSecuritiesCurrent AvailableForSaleSecuritiesCurrent DebtSecuritiesCurrent DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent", "CurrentFinancialAssets OtherCurrentFinancialAssets"),
    "cst": ("b", "CashCashEquivalentsAndShortTermInvestments", ""),
    "rec": ("b", "AccountsReceivableNetCurrent ReceivablesNetCurrent AccountsNotesAndLoansReceivableNetCurrent AccountsAndOtherReceivablesNetCurrent", "CurrentTradeReceivables TradeReceivables TradeAndOtherCurrentReceivables"),
    "inv": ("b", "InventoryNet InventoryRealEstate InventoryNetOfAllowancesCustomerAdvancesAndProgressBillings", "Inventories"),
    "loans": ("b", "FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss LoansAndLeasesReceivableNetReportedAmount FinancingReceivableAfterAllowanceForCreditLoss NotesReceivableNet", ""),
    "ppe": ("b", "PropertyPlantAndEquipmentNet PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization RealEstateInvestmentPropertyNet PublicUtilitiesPropertyPlantAndEquipmentNet", "PropertyPlantAndEquipment"),
    "rou": ("b", "OperatingLeaseRightOfUseAsset", "RightofuseAssets"),
    "goodwill": ("b", "Goodwill", "Goodwill"),
    "intang": ("b", "IntangibleAssetsNetExcludingGoodwill FiniteLivedIntangibleAssetsNet", "IntangibleAssetsOtherThanGoodwill"),
    "invest": ("b", "LongTermInvestments MarketableSecuritiesNoncurrent AvailableForSaleSecuritiesDebtSecuritiesNoncurrent AvailableForSaleSecuritiesNoncurrent EquityMethodInvestments", "InvestmentAccountedForUsingEquityMethod"),
    "tl": ("b", "Liabilities", "Liabilities"),
    "cl": ("b", "LiabilitiesCurrent", "CurrentLiabilities"),
    "pay": ("b", "AccountsPayableCurrent AccountsPayableTradeCurrent AccountsPayableAndAccruedLiabilitiesCurrent", "TradeAndOtherCurrentPayablesToTradeSuppliers TradeAndOtherCurrentPayables"),
    "defrev": ("b", "ContractWithCustomerLiabilityCurrent DeferredRevenueCurrent DeferredRevenueAndCreditsCurrent", "CurrentContractLiabilities"),
    "deposits": ("b", "Deposits", ""),
    "dc": ("b", "DebtCurrent", ""),
    "ltdc": ("b", "LongTermDebtCurrent LongTermDebtAndCapitalLeaseObligationsCurrent NotesPayableCurrent", "CurrentPortionOfLongtermBorrowings"),
    "stb": ("b", "ShortTermBorrowings OtherShortTermBorrowings", "ShorttermBorrowings"),
    "cp": ("b", "CommercialPaper", ""),
    "ltd": ("b", "LongTermDebtNoncurrent LongTermDebtAndCapitalLeaseObligations LongTermNotesPayable LongTermNotesAndLoans", "NoncurrentPortionOfNoncurrentBorrowings LongtermBorrowings"),
    "ltdt": ("b", "LongTermDebt LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities DebtLongtermAndShorttermCombinedAmount", "Borrowings"),
    "oplc": ("b", "OperatingLeaseLiabilityCurrent", "CurrentLeaseLiabilities"),
    "opln": ("b", "OperatingLeaseLiabilityNoncurrent", "NoncurrentLeaseLiabilities"),
    "oplt": ("b", "OperatingLeaseLiability", "LeaseLiabilities"),
    "finc": ("b", "FinanceLeaseLiabilityCurrent CapitalLeaseObligationsCurrent", ""),
    "finn": ("b", "FinanceLeaseLiabilityNoncurrent CapitalLeaseObligationsNoncurrent", ""),
    "mez": ("b", "TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterests RedeemableNoncontrollingInterestEquityCarryingAmount TemporaryEquityCarryingAmountAttributableToParent", ""),
    "minor": ("b", "MinorityInterest", "NoncontrollingInterests"),
    "pref": ("b", "PreferredStockValue PreferredStockValueOutstanding PreferredStockIncludingAdditionalPaidInCapitalNetOfDiscount", ""),
    "eqs": ("b", "StockholdersEquity", "EquityAttributableToOwnersOfParent"),
    "eqall": ("b", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "Equity"),
    "re": ("b", "RetainedEarningsAccumulatedDeficit", "RetainedEarnings"),
    "no": ("n", "CommonStockSharesOutstanding", "NumberOfSharesOutstanding"),
    "ni": ("n", "CommonStockSharesIssued", "NumberOfSharesIssued"),
    "nt": ("n", "TreasuryStockCommonShares TreasuryStockShares", ""),
    # nakit akışı
    "cfo": ("a", "NetCashProvidedByUsedInOperatingActivities NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", "CashFlowsFromUsedInOperatingActivities"),
    "dda": ("a", "DepreciationDepletionAndAmortization DepreciationAmortizationAndAccretionNet DepreciationAndAmortization", "AdjustmentsForDepreciationAndAmortisationExpense DepreciationAndAmortisationExpense"),
    "depo": ("a", "Depreciation OtherDepreciationAndAmortization", "DepreciationExpense"),
    "amo": ("a", "AmortizationOfIntangibleAssets AdjustmentForAmortization", "AmortisationExpense"),
    "sbc": ("a", "ShareBasedCompensation AllocatedShareBasedCompensationExpense", "AdjustmentsForSharebasedPayments"),
    "wc": ("a", "IncreaseDecreaseInOperatingCapital", "IncreaseDecreaseInWorkingCapital"),
    "capex": ("a", "PaymentsToAcquirePropertyPlantAndEquipment PaymentsToAcquireProductiveAssets PaymentsToAcquireOtherProductiveAssets PaymentsForCapitalImprovements PaymentsToAcquireOtherPropertyPlantAndEquipment", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
    "acq": ("a", "PaymentsToAcquireBusinessesNetOfCashAcquired PaymentsToAcquireBusinessesAndInterestInAffiliates", "CashFlowsUsedInObtainingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities"),
    "cfi": ("a", "NetCashProvidedByUsedInInvestingActivities NetCashProvidedByUsedInInvestingActivitiesContinuingOperations", "CashFlowsFromUsedInInvestingActivities"),
    "divp": ("a", "PaymentsOfDividends PaymentsOfDividendsCommonStock PaymentsOfOrdinaryDividends", "DividendsPaidClassifiedAsFinancingActivities DividendsPaidToEquityHoldersOfParentClassifiedAsFinancingActivities"),
    "buyback": ("a", "PaymentsForRepurchaseOfCommonStock PaymentsForRepurchaseOfEquity", "PaymentsToAcquireOrRedeemEntitysShares"),
    "issue": ("a", "ProceedsFromIssuanceOfCommonStock ProceedsFromStockOptionsExercised ProceedsFromIssuanceOrSaleOfEquity", "ProceedsFromIssuingShares"),
    "debtin": ("a", "ProceedsFromIssuanceOfLongTermDebt ProceedsFromIssuanceOfDebt ProceedsFromIssuanceOfSeniorLongTermDebt ProceedsFromDebtNetOfIssuanceCosts", "ProceedsFromBorrowingsClassifiedAsFinancingActivities"),
    "debtout": ("a", "RepaymentsOfLongTermDebt RepaymentsOfDebt RepaymentsOfDebtAndCapitalLeaseObligations RepaymentsOfLongTermDebtAndCapitalSecurities", "RepaymentsOfBorrowingsClassifiedAsFinancingActivities"),
    "cff": ("a", "NetCashProvidedByUsedInFinancingActivities NetCashProvidedByUsedInFinancingActivitiesContinuingOperations", "CashFlowsFromUsedInFinancingActivities"),
}
BUYUK = {"rev": 4, "dda": 3, "sti": 7}                           # toplamın bir parçası da benzer adla ayrıca yazılabiliyor (McDonald's: yalnız lokanta amortismanı)
CIKIS = ("capex", "acq", "divp", "buyback", "debtout")           # belgede ödeme olarak artı yazılır; tabloda nakit çıkışı eksidir
KABA_OLUR = ("depo", "amo")                                      # yalnız dipnotta "22,0 milyar" diye geçse de alınır (Microsoft)
SAPMA = 27                                                       # dönem sonu, ay sonundan en çok bu kadar gün ayrılır (12 haftalık çeyrekleri olan PepsiCo'da 25)
SURE = {3: (77, 120), 6: (160, 200), 9: (245, 290), 12: (350, 380)}                # ay → gün; 12 ve 16 haftalık çeyrekler (Costco, Kroger) içinde
AYNI_CAG = 400                                                   # farkı alınan iki toplam en çok bu kadar gün arayla verilmiş belgelerden: ayrı tanımlar birbirinden çıkarılmasın
GEC = 270                                                        # dönem bittikten bu kadar gün sonra verilmiş belge o dönemin ilk belgesi değildir (sayısal kayıt 2009'da başladı)
ORANLAR = (1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50, 100)          # hisse bölünmesinde görülen oranlar; tersi birleşme
RAPOR = ("10-K", "10-Q", "20-F", "40-F")
SURUM = 1
_ADAY: List[Tuple[str, str, str, int]] = []                      # (küme, kaynağın adı, kalem, sıra)
for _k, (_t0, _g, _i) in KALEM.items():
    _ADAY += [(ns, x, _k, n) for n, (ns, x) in enumerate([("us-gaap", x) for x in _g.split()] + [("ifrs-full", x) for x in _i.split()])]


@functools.lru_cache(maxsize=4096)
def _t(s: str) -> dt.date:
    return dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def _son(ay: int) -> dt.date:
    """Ay sayısı (yıl × 12 + ay − 1) → ayın son günü"""
    y, a = divmod(ay, 12)
    return dt.date(y, a + 1, calendar.monthrange(y, a + 1)[1])


def gun(ay: int) -> int:
    """Ay sayısı → 20260930"""
    d = _son(ay)
    return d.year * 10000 + d.month * 100 + d.day


def ay(d: int) -> int:
    """20260930 → ay sayısı"""
    return d // 10000 * 12 + d // 100 % 100 - 1


class _Takvim:
    """Şirketin mali takvimi. Dönem sonlarını ay sonuna oturtur: yılı eylülün son cumartesisinde biten Apple'da da, 12 haftalık çeyrekleri olan Costco'da da çeyrekler üçer ay arayla dizilir."""

    def __init__(self, yillar: Iterable[dt.date]):
        self.y = sorted(set(yillar)) or [dt.date(2000, 12, 31)]                          # ilk yıllık raporunu daha vermemiş şirket: aralık varsayılır
        self.a = [d.year * 12 + d.month - 1 - (d.day <= 15) for d in self.y]            # 1 Şubat'ta biten yıl ocak yılıdır
        self.memo: Dict[dt.date, Optional[int]] = {}

    def _yil(self, d: dt.date) -> int:
        """O sırada geçerli olan yıl sonu ayı: ilk gelen yıl sonununki"""
        return self.a[next((i for i, x in enumerate(self.y) if x >= d - dt.timedelta(days=20)), -1)]

    def ay(self, d: dt.date) -> Optional[int]:
        if d not in self.memo:
            f, b = self._yil(d), d.year * 12 + d.month - 1
            u = min((abs((_son(x) - d).days), x) for x in range(b - 2, b + 2) if (x - f) % 3 == 0)
            self.memo[d] = u[1] if u[0] <= SAPMA else None
        return self.memo[d]

    def yilsonu(self, ay: int) -> bool:
        return (ay - self._yil(_son(ay))) % 12 == 0


def _satir(hs: Sequence[dict], adlar: Sequence[str]) -> Iterable[Tuple[str, dict]]:
    """Adı geçen kalemlerin kayıtları, birimiyle. Genel kurul bildirimleri (DEF 14A) alınmaz: ücret tablosu kendi "net kâr"ını yazar (Verizon'da azınlık payı içinde)."""
    for v in hs:
        for ns in ("us-gaap", "ifrs-full"):
            for ad in adlar:
                for u, q in ((v["facts"].get(ns) or {}).get(ad) or {"units": {}})["units"].items():
                    for x in q:
                        if "14" not in x["form"]:
                            yield u, x


ANA = ("Assets", "NetIncomeLoss", "ProfitLoss", "NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities", "StockholdersEquity", "Equity", "IncomeTaxExpenseBenefit")


def _para(hs: Sequence[dict]) -> str:
    """Rapor parası: tutarların en son yazıldığı para. Aynı güne iki para varsa (okura kolaylık olsun diye dolar çevirisi de verenler) kaydı çok olan."""
    n: Dict[str, List[Any]] = {}
    for u, x in _satir(hs, ANA):
        if len(u) == 3 and u.isupper():
            z = n.setdefault(u, ["", 0])
            z[0], z[1] = max(z[0], x["end"]), z[1] + 1
    son = max((z[0] for z in n.values()), default="")
    return max((u for u in n if n[u][0] >= f"{int(son[:4]) - 1}{son[4:]}"), key=lambda u: n[u][1]) if son else ""


# --- ham yanıttan saklanan biçime ----------------------------------------------------------------------------------------------
Suru = List[Tuple[float, int]]                                   # bir değerin geçtiği belgeler, eskiden yeniye: [(değer, belge sırası)]


def _bolunme(S: Dict[str, Dict[Tuple[int, int], Suru]]) -> List[List[float]]:
    """Hisse bölünmeleri, belgelerin kendisinden: aynı dönemin ortalama pay sayısı iki belge arasında tam bir oranda, hisse başı kâr da ters oranda değişmişse. Pay sayısını sınıflara ayırıp yazan
    şirkette (Alphabet) yalnız hisse başı kâra bakılır, o zaman üç ayrı dönem aranır. [[yeni sayıyla yazan ilk belge, oran]]"""
    olay: List[List[float]] = []                                 # oran, eski sayıyla yazan son belge, yeniyle yazan ilk belge, kanıt
    oranlar = ORANLAR + tuple(1 / x for x in ORANLAR)
    for pay, kar in (("nd", "eps"), ("nb", "epsb")):
        for k in set(S[pay]) | set(S[kar]):
            n, e = S[pay].get(k, []), dict((d, v) for v, d in S[kar].get(k, ()))
            for q, w in ((n, 2), ([(1 / v, d) for v, d in S[kar].get(k, ()) if abs(v) >= 0.1] if not n else [], 1)):
                for (a, i), (b, j) in zip(q, q[1:]):
                    if i == j or a * b <= 0:
                        continue
                    o = min(oranlar, key=lambda x: abs(math.log(b / a / x)))
                    tutar = i in e and j in e and abs(e[i] / o - e[j]) <= 0.0051 + (0.02 if w == 2 else 0.0) * abs(e[j])
                    if abs(b / a / o - 1) > (0.02 if w == 2 else 0.1) or w == 1 and not tutar:
                        continue
                    x = next((x for x in olay if x[0] == o and x[1] < j and i < x[2]), None)
                    if x:
                        x[1], x[2], x[3] = max(x[1], i), min(x[2], j), x[3] + w + tutar
                    else:
                        olay.append([o, i, j, w + tutar])
    return sorted([int(x[2]), x[0]] for x in olay if x[3] > 2)


def _birim_duzelt(S: Dict[str, Dict[Tuple[int, int], Suru]]) -> None:
    """Pay sayısını bin ya da milyon olarak yazıp birimini bildirmeyen belgeler (NVIDIA 2010: 606.732): net kâr ÷ hisse başı kârın gösterdiği sayının binde biriyse düzeltilir."""
    kat: Dict[Tuple[str, int], float] = {}
    ort: Dict[int, float] = {}
    for n, e in (("nd", "eps"), ("nb", "epsb")):
        for k, q in S[n].items():
            kar, net = ({d: v for v, d in x} for x in (S[e].get(k, ()), S["nis"].get(k) or S["all"].get(k, ())))
            for v, d in q:
                if v > 0 and abs(kar.get(d, 0)) >= 0.02 and net.get(d):
                    r = abs(net[d] / kar[d]) / v
                    ort[d] = v * next((o for o in (1000.0, 1000000.0) if 0.4 * o < r < 2.5 * o), 1.0)
                    kat[(n, d)] = ort[d] / v
    for n in ("nd", "nb", "no", "ni", "nt"):
        for k, q in S[n].items():
            S[n][k] = [(v * (kat.get((n, d), 1.0) if n in ("nd", "nb") else 1.0 if not v or not 300 < ort.get(d, 0) / v < 3000 else 1000.0), d) for v, d in q]


def coz(ham: Sequence[Tuple[int, dict]]) -> Optional[dict]:
    """[(CIK, kaynağın yanıtı)] → saklanan biçim. Birden çok yanıt, şirketin eski numarasındaki geçmişidir (Google → Alphabet)."""
    hs = [v for _, v in ham if v.get("facts")]
    ccy = _para(hs)
    if not ccy:
        return None
    tk = _Takvim(_t(x["end"]) for u, x in _satir(hs, ANA) if x.get("start") and x["form"][:4] in ("10-K", "20-F", "40-F") and 350 <= (_t(x["end"]) - _t(x["start"])).days <= 380)
    uclar = {x["end"] for _, x in _satir(hs, ANA)}               # tablo günleri; satın alma günü gibi başka günlere yazılmış tutarlar bilançoya karışmasın
    birim = {"a": ccy, "b": ccy, "p": ccy + "/shares", "s": "shares", "n": "shares"}
    belge: Dict[str, Tuple[str, str, int]] = {}                  # no → (verildiği gün, tür, CIK)
    yuvar: Dict[str, List[int]] = {}                             # no → [tutar sayısı, yüz milyona, milyona, yüz bine, bine tam bölünen]
    ana: Dict[str, int] = {}                                     # no → belgenin asıl dönemi
    H: Dict[str, Dict[Tuple[str, int], Dict[int, Dict[int, float]]]] = {k: {} for k in KALEM}        # kalem → (belge, süre) → aday sırası → {dönem: değer}
    bitis: Dict[int, dt.date] = {}
    memo: Dict[Tuple[Optional[str], str], Optional[Tuple[int, int]]] = {}

    def yer(a: Optional[str], b: str) -> Optional[Tuple[int, int]]:
        """(başlangıç, bitiş) → (dönem, ay olarak süre)"""
        if (a, b) not in memo:
            e, r = _t(b), None
            L = tk.ay(e) if b in uclar else None
            if L is not None:
                if a is None:
                    r = (L, 0)
                else:
                    z, g = tk.ay(_t(a) - dt.timedelta(days=1)), (e - _t(a)).days
                    m = L - z if z is not None else 0
                    r = (L, m) if m in SURE and SURE[m][0] <= g <= SURE[m][1] else None
            memo[(a, b)] = r
        return memo[(a, b)]

    kapak: Dict[str, float] = {}
    for cik, v in ham:
        f = v.get("facts") or {}
        for ns, ad, key, sira in _ADAY:
            q = (f.get(ns) or {}).get(ad)
            tur = KALEM[key][0]
            for x in q["units"].get(birim[tur], ()) if q else ():
                if "14" in x["form"] or x.get("val") is None or bool(x.get("start")) != (tur in "aps"):
                    continue
                y = yer(x.get("start"), x["end"])
                if not y:
                    continue
                no, (L, m) = x["accn"], y
                belge.setdefault(no, (x["filed"], x["form"], cik))
                bitis[L] = _t(x["end"])
                if tur in "ab" and x["val"]:
                    c = yuvar.setdefault(no, [0, 0, 0, 0, 0])
                    c[0] += 1
                    for i, b in enumerate((100000000, 1000000, 100000, 1000)):
                        c[i + 1] += x["val"] % b == 0
                if ad in ANA and L > ana.get(no, 0):
                    ana[no] = L
                H[key].setdefault((no, m), {}).setdefault(sira, {}).setdefault(L, float(x["val"]))
        for x in (((f.get("dei") or {}).get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}).get("shares", ()):
            if x.get("val") and "14" not in x["form"]:
                kapak[x["accn"]] = max(float(x["val"]), kapak.get(x["accn"], 0))
    if not belge:
        return None
    sirali = sorted(belge, key=lambda n: (belge[n][0], n))
    no_i = {n: i for i, n in enumerate(sirali)}
    vg = [_t(belge[n][0]).toordinal() for n in sirali]
    basamak = [next((b for i, b in enumerate((1000000, 100000, 1000)) if yuvar.get(n) and yuvar[n][i + 2] >= 0.97 * yuvar[n][0]), 1) for n in sirali]

    def kaba(no: str, ds: Iterable[float]) -> bool:
        """Tablodan değil, metinden alınmış yuvarlak sayılar mı ("yaklaşık 23,0 milyar dolar")? Belgenin öteki tutarları milyonla yazılmışken iki yılı da yüz milyona tam bölünüyorsa öyledir."""
        c, q = yuvar.get(no) or [1, 1], [x for x in ds if x]
        return len(q) > 1 and c[1] < 0.2 * c[0] and all(x % 100000000 == 0 for x in q)

    S: Dict[str, Dict[Tuple[int, int], Suru]] = {}
    for key, ds in H.items():
        tur, isaret = KALEM[key][0], -1 if key in CIKIS else 1
        g: Dict[Tuple[int, int], Suru] = {}
        for (no, m), ad in ds.items():
            L = ana.get(no, 0)
            q = [i for i in sorted(ad) if tur not in "abn" or key in KABA_OLUR or not kaba(no, ad[i].values())]
            q = [i for i in q if L in ad[i]] or q
            if not q:
                continue
            b = [i for i in q if i < BUYUK.get(key, 0)]
            i = max(b, key=lambda i: ad[i].get(L) or max(ad[i].values())) if b else q[0]
            for d, x in ad[i].items():
                g.setdefault((d, m), []).append((abs(x) if key == "intexp" else x * isaret, no_i[no]))
        S[key] = {k: sorted(q, key=lambda x: x[1]) for k, q in g.items()}
    _birim_duzelt(S)
    S["nk"] = {}                                                 # belgenin kapağındaki pay sayısı, belgenin asıl dönemine yazılır
    for no, x in kapak.items():
        if no in no_i and no in ana:
            S["nk"].setdefault((ana[no], 0), []).append((x, no_i[no]))

    def ayni(key: str, a: Tuple[float, int], b: Tuple[float, int]) -> bool:
        """Yalnız yuvarlama farkı mı? Belge milyonla yazıyorsa yarım milyon, hisse başı değerde yarım kuruş."""
        tur = KALEM[key][0] if key in KALEM else "n"
        if tur == "p":
            return abs(a[0] - b[0]) < 0.0051
        return abs(a[0] - b[0]) <= 0.51 * max(basamak[a[1]], basamak[b[1]], 1) or tur in "sn" and abs(a[0] - b[0]) < 0.002 * abs(a[0])

    def sik(key: str, q: Suru) -> list:
        out: Suru = []
        for x in q:
            if not out or not ayni(key, out[-1], x):
                out.append(x)
        return [y for x in out for y in x]

    def bilinen(key: str, L: int, m: int, t: int) -> Optional[Tuple[float, int]]:
        """O gün bilinen toplam: belgenin kendi yazdığı, yoksa çeyreklerin toplamı. Çok eski belgeninki alınmaz."""
        g = S[key]
        al = lambda L, m: next((x for x in reversed(g.get((L, m), ())) if t - AYNI_CAG < vg[x[1]] <= t), None)
        z = al(L, m)
        if z or m == 3:
            return z
        q = [al(L - 3 * i, 3) for i in range(m // 3)]
        return (sum(x[0] for x in q if x), next(x[1] for x in q if x)) if all(q) else None

    out: Dict[str, Dict[str, Dict[int, list]]] = {"Y": {}, "Q": {}, "F": {}, "B": {}}
    for key, h in S.items():
        for (L, m), q in h.items():
            p = "B" if m == 0 else "Y" if m == 12 and tk.yilsonu(L) else "Q" if m == 3 else ""
            if p:
                out[p].setdefault(key, {})[L] = sik(key, q)
            if key not in KALEM or KALEM[key][0] != "a" or m in (0, 3) or (L, 3) in h or not tk.yilsonu(L - m) or (m != 12 and (L, 12) in h and tk.yilsonu(L)):
                continue
            z: List[Tuple[float, int, int]] = []                 # çeyreği tek başına yazılmamış: birikimli toplamların farkı
            for x, d in q:
                b0 = bilinen(key, L - 3, m - 3, vg[d])
                if b0 and (not z or not ayni(key, z[-1][:2], (x - b0[0], d))):
                    z.append((x - b0[0], d, b0[1]))
            if z:
                out["F"].setdefault(key, {})[L] = [y for x in z for y in x]
    Y, C = out["Y"], [out["Q"], out["F"]]
    olan = lambda ps: sorted({L for p in ps for k in ("nis", "all", "cfo", "rev") for L in p.get(k, ())})
    return {"v": SURUM, "ccy": ccy, "belge": [[n, belge[n][1], int(belge[n][0].replace("-", "")), belge[n][2]] for n in sirali], "bol": _bolunme(S), "gun": {L: d.year * 10000 + d.month * 100 + d.day for L, d in bitis.items() if d != _son(L)},
            "yil": olan([Y]), "cey": olan(C), **out}


# --- okuma ---------------------------------------------------------------------------------------------------------------------
Al = Callable[[str], Optional[float]]


def _top(*xs: Optional[float]) -> Optional[float]:
    q = [x for x in xs if x is not None]
    return sum(q) if q else None


def _ilk(*xs: Optional[float]) -> Optional[float]:
    return next((x for x in xs if x is not None), None)


def _fark(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None else a - b


def _iki(a: Optional[float], b: Optional[float]) -> Optional[float]:
    """İkisi de varsa toplamları"""
    return None if a is None or b is None else a + b


def _rev(g: Al) -> Optional[float]:
    return _ilk(_iki(g("nii"), g("nonii")), g("rev"), _iki(g("cogs"), g("gross")))


def _net(g: Al) -> Optional[float]:
    return _ilk(g("nic"), g("nis"), _fark(g("all"), g("mi") or 0))


def _pbt(g: Al) -> Optional[float]:
    return _ilk(g("pbt"), _iki(g("pbtd"), g("pbtf")), _fark(_iki(_ilk(g("all"), _top(g("nis"), g("mi"))), g("tax")), g("disc") or 0))


def _intexp(g: Al) -> Optional[float]:
    x = g("intnet")
    return _ilk(g("intexp"), -x if x is not None and x < 0 else None)


def _op(g: Al) -> Optional[float]:
    return _ilk(g("op"), _iki(_pbt(g), _intexp(g) or 0))


def _dep(g: Al) -> Optional[float]:
    return _ilk(g("dda"), _iki(g("depo"), g("amo") or 0))


def _kvb(g: Al) -> Optional[float]:
    """Kısa vadeli finansal borç, kiralama hariç. Aynı tutar iki adla yazılmışsa (IBM) bir kez sayılır; finansman bonosu, küçük kalan "diğer" borca eklenir (Coca-Cola).
    Uzun vadeli borç toplamın kendisiyse, vadesi yaklaşan kısım da uzun vadeli yazılmıştır (McDonald's, Chevron)."""
    a, b, c = g("ltdc"), g("stb"), g("cp")
    if g("ltd") is not None and g("ltd") == g("ltdt"):
        return b or 0.0
    b = _ilk(b, c) if b is None or c is None or c <= b else b + c
    return _ilk(g("dc"), a if a == b else _top(a, b))


def _uvb(g: Al) -> Optional[float]:
    x = g("ltdt")
    return _ilk(g("ltd"), max(0.0, x - (_kvb(g) or 0)) if x is not None else None)


def _kira(g: Al, kisa: bool) -> Optional[float]:
    return _top(g("oplc"), g("finc")) if kisa else _top(_ilk(g("opln"), g("oplt") if g("oplc") is None else None), g("finn"))


def _borc(g: Al) -> Optional[float]:
    return _top(_kvb(g), _uvb(g))


def _cash(g: Al) -> Optional[float]:
    x = g("nakitk")                                              # yalnız kısıtlı nakitle birlikte yazan şirket (Chevron)
    return _ilk(g("cash"), x - (g("kisk") or 0) - (g("kisu") or 0) if x is not None else None, g("due"))


def _likit(g: Al) -> Optional[float]:
    return _top(_cash(g), g("sti")) if g("sti") is not None else _ilk(g("cst"), _cash(g))


def _n(g: Al) -> Optional[float]:
    """Dönem sonu pay sayısı. "Çıkarılmış pay" kiminde geri alınanlar düşülmüş, kiminde düşülmemiştir; belgenin kapağındaki sayıya (yoksa ortalamaya) uyanı alınır."""
    no, ni, nt, k = g("no"), g("ni"), g("nt"), _ilk(g("nk"), g("nb"), g("nd"))
    q = [x for x in (no, _fark(no, nt) if no == ni else None, _fark(ni, nt), ni) if x is not None and x > 0]
    x = min(q, key=lambda x: abs(math.log(x / k))) if q and k else _ilk(*q)
    return x if x and (not k or 0.78 < x / k < 1.28) else k


def _eq(g: Al) -> Optional[float]:
    return _fark(_ilk(g("eqs"), _fark(g("eqall"), g("minor") or 0)), g("pref") or 0)


# hesaplanan ya da birden çok kaynağı olan kalem → formülü. Buradaki adlar ekranın adlarıdır; KALEM'deki öteki adlar belgede yazdığı gibi alınır
TURET: Dict[str, Callable[[Al], Optional[float]]] = {
    "rev": _rev, "gross": lambda g: _ilk(g("gross"), _fark(_rev(g), g("cogs"))), "sga": lambda g: _ilk(g("sga"), _iki(g("sm"), g("ga"))), "op": _op, "intexp": _intexp, "dep": _dep, "ebitda": lambda g: _iki(_op(g), _dep(g)), "pbt": _pbt, "net": _net,
    "cash": _cash, "cashst": _likit, "kvb": _kvb, "uvb": _uvb, "borc": _borc, "kira": lambda g: _top(_kira(g, True), _kira(g, False)), "netborc": lambda g: _fark(_borc(g), _likit(g)),
    "eq": _eq, "tbv": lambda g: _fark(_eq(g), (g("goodwill") or 0) + (g("intang") or 0)), "liab": lambda g: _ilk(g("tl"), _fark(g("assets"), _ilk(g("eqall"), _iki(g("eqs"), g("minor") or 0), 0) + (g("mez") or 0))),
    "n": _n, "fcf": lambda g: _iki(g("cfo"), g("capex")),
}
ANLIK = {"cash", "cashst", "kvb", "uvb", "borc", "kira", "netborc", "eq", "tbv", "liab", "n"} | {k for k, v in KALEM.items() if v[0] in "bn"}


class Surum(NamedTuple):
    """Bir değerin bir belgedeki hâli"""
    v: float                                                     # bugünkü pay sayısına göre
    ham: float                                                   # belgede yazdığı gibi
    d: int                                                       # belgenin sırası
    once: Optional[int] = None                                   # fark alınarak bulunduysa öteki belge


class Iz(NamedTuple):
    v: Optional[float]                                           # son hâli
    ilk: Optional[float]                                         # ilk açıklandığı hâli
    surum: List[Surum]                                           # belgede yazan kalemse sürümleri
    belge: List[int]                                             # hesaplandıysa kullanılan belgeler
    degisti: bool


class Duzeltme(NamedTuple):
    key: str
    L: int
    ilk: Surum
    son: Surum
    d: int                                                       # değiştiren belge
    neden: str                                                   # rapor | kar | adi | satilan | sinif | enflasyon


class Tablo:
    """Şirketin bütün dönemleri. Dönemler ay sayısıdır (gun() ile güne çevrilir); t: Y yıl, Q çeyrek, T son 12 ay."""

    def __init__(self, v: dict):
        self.ccy: str = v["ccy"]
        self.belge: List[list] = v["belge"]
        self.bol: List[Tuple[int, float]] = [(int(i), o) for i, o in v["bol"]]
        self.yil, self.cey = [int(x) for x in v["yil"]], [int(x) for x in v["cey"]]
        self.bitis = {int(L): d for L, d in v["gun"].items()}
        self.Y, self.Q, self.F, self.B = ({k: {int(L): q for L, q in g.items()} for k, g in v[p].items()} for p in "YQFB")
        self.memo: Dict[Tuple[str, int, str, bool], Optional[float]] = {}
        self.brut = True                                         # brüt kâr satış ile maliyetin farkından bulunabilir mi (petrol, elektrik, taşımacılıkta "maliyet" yalnız bir kısmıdır)

    def oran(self, d: int, e: Optional[int] = None) -> float:
        """d. belgeden sonra (e verilirse e. belgeye kadar) olan bölünmelerin çarpımı"""
        x = 1.0
        for i, o in self.bol:
            if d < i and (e is None or i <= e):
                x *= o
        return x

    def surumler(self, key: str, L: int, t: str = "Y") -> List[Surum]:
        """Belgede yazan bir kalemin o dönemdeki bütün hâlleri, eskiden yeniye"""
        tur = KALEM[key][0] if key in KALEM else "n"
        q = (self.B if tur in "bn" else self.Y if t == "Y" else self.Q).get(key, {}).get(L)
        k = 2
        if q is None and t == "Q":
            q, k = self.F.get(key, {}).get(L), 3
        c = lambda d: 1.0 if tur in "ab" else 1 / self.oran(d) if tur == "p" else self.oran(d)
        return [Surum(q[i] * c(q[i + 1]), q[i], q[i + 1], q[i + 2] if k == 3 else None) for i in range(0, len(q), k)] if q else []

    def ham(self, key: str, L: int, t: str = "Y", son: bool = True) -> Optional[float]:
        """Belgede yazan kalemin değeri; t=T için son dört çeyreğin toplamı (pay sayısında ortalaması)"""
        k = (key, L, t, son)
        if k not in self.memo:
            self.memo[k] = self._ham(*k)
        return self.memo[k]

    def _ham(self, key: str, L: int, t: str, son: bool) -> Optional[float]:
        if t == "T" and not (key in ANLIK or key not in KALEM):
            q = [self.ham(key, L - 3 * i, "Q", son) for i in range(4)]
            return None if None in q else sum(q) / (4 if KALEM[key][0] == "s" else 1)      # type: ignore[arg-type]
        s = self.surumler(key, L, t)
        if s:
            return s[-1 if son else 0].v
        return self._son_ceyrek(key, L, son) if t == "Q" and key in ("eps", "epsb", "nd", "nb") and L in self.yil else None

    def _son_ceyrek(self, key: str, L: int, son: bool) -> Optional[float]:
        """Yılın son çeyreğinin pay sayısı ve hisse başı kârı belgede yazmaz: pay sayısı yıl ortalamasından, hisse başı kâr çeyreğin net kârından bulunur."""
        n = "nd" if key in ("eps", "nd") else "nb"
        y, q = self.ham(n, L, "Y", son), [self.ham(n, L - 3 * i, "Q", son) if L - 3 * i not in self.yil else None for i in (1, 2, 3)]
        if y is None:
            return None
        x = 4 * y - sum(q) if None not in q else y                                          # type: ignore[arg-type]
        x = x if 0.8 * y < x < 1.25 * y else y
        if key == n:
            return x
        net = self.deger("net", L, "Q", son)
        return net / x if net is not None and x else None

    def deger(self, key: str, L: int, t: str = "Y", son: bool = True) -> Optional[float]:
        return self.izle(key, L, t, son)[0]

    def izle(self, key: str, L: int, t: str = "Y", son: bool = True) -> Tuple[Optional[float], Dict[str, float]]:
        """(değer, hesabında bakılan ve dolu olan kalemler)"""
        gor: Dict[str, float] = {}

        def g(k: str) -> Optional[float]:
            x = self.ham(k, L, t, son)
            if x is not None:
                gor[k] = x
            return x
        if key == "gross" and not self.brut:
            return g("gross"), gor
        return (TURET[key](g) if key in TURET else g(key)), gor

    def iz(self, key: str, L: int, t: str = "Y") -> "Iz":
        """Değerin nereden geldiği ve sonradan değişip değişmediği"""
        v, gor = self.izle(key, L, t)
        ilk = self.deger(key, L, t, False)
        if v is None:
            return Iz(None, None, [], [], False)
        tek = t != "T" or key in ANLIK
        ad = next((k for k, x in gor.items() if x == v and tek and self.surumler(k, L, t)), "")
        if ad:
            s = self.surumler(ad, L, t)
            return Iz(v, s[0].v, s, [], any(self.degisti(ad, a, b) for a, b in zip(s, s[1:])))
        q = [L - 3 * i for i in range(4)] if not tek else [L]
        ds = {x[-1].d for k in gor for M in q for x in [self.surumler(k, M, "Q" if not tek else t)] if x}
        if key in ("eps", "nd", "epsb", "nb"):                   # son çeyrek: yılın ortalamasından
            ds |= {x[-1].d for x in [self.surumler("nd", L, "Y")] if x}
        fark = ilk is not None and abs(v - ilk) > 0.001 * max(abs(v), abs(ilk))
        return Iz(v, ilk, [], sorted(ds), fark and any(self.degisti(k, a, b) for k in gor for M in q for x in [self.surumler(k, M, "Q" if not tek else t)] for a, b in zip(x, x[1:])))

    def degisti(self, key: str, a: Surum, b: Surum) -> bool:
        """İki belgedeki değer gerçekten farklı mı? Hisse bölünmesi değişiklik sayılmaz; bölünmenin yuvarlama payı da."""
        tur = KALEM[key][0] if key in KALEM else "n"
        if tur == "p":
            return abs(a.v - b.v) > 0.0051 * sum(abs(x.v / x.ham) for x in (a, b) if x.ham)
        return tur in "ab" or abs(a.v - b.v) > 0.004 * abs(a.v)

    def duzeltmeler(self, keys: Sequence[str], t: str = "Y", en_az: float = 0.005) -> List["Duzeltme"]:
        """Sonradan değişen rakamlar, yeniden eskiye. Yalnız belgede yazan kalemler: hesaplananlar bunlardan çıkar. en_az: bundan küçük oransal fark yazılmaz."""
        out = []
        for L in reversed(self.donemler(t)):
            for key in keys:
                v, gor = self.izle(key, L, t)
                ad = next((k for k, x in gor.items() if x == v), "")
                s = self.surumler(ad, L, t) if ad else []
                if len(s) < 2 or abs(s[-1].v - s[0].v) <= en_az * max(abs(s[0].v), abs(s[-1].v)):
                    continue
                d = next((b.d for a, b in reversed(list(zip(s, s[1:]))) if self.degisti(ad, a, b)), None)
                if d is not None:
                    out.append(Duzeltme(key, L, s[0], s[-1], d, self._neden(ad, L, t, d)))
        return out

    def _neden(self, key: str, L: int, t: str, d: int) -> str:
        """Değişikliğin türü, tablolardan anlaşıldığı kadarıyla. Gerçek nedeni belgede yazar."""
        if self.ccy == "TRY":
            return "enflasyon"
        if any(b[1].endswith("/A") and b[2] == self.belge[d][2] for b in self.belge):          # aynı gün verilen çeyrek raporu da düzeltilmiş rakamı taşır (Apple, 25 Ocak 2010)
            return "rapor"
        net = next((x for k in ("nis", "all", "nic") for x in [self.surumler(k, L, t if KALEM[key][0] in "aps" else "Y")] if x), [])
        if any(abs(a.v - b.v) > 0.005 * abs(a.v) for a, b in zip(net, net[1:])):
            return "kar"
        if key == "nic":                                         # JPMorgan 2016: aynı satır önce 22.583, sonra 22.834 milyon; net kâr ikisinde de 24.733
            return "adi"
        z = self.surumler("disc", L, t if KALEM[key][0] in "aps" else "Y")
        return "satilan" if z and z[-1].v and key in ("rev", "cogs", "gross", "op", "pbt", "tax", "cfo", "capex", "rd", "sga", "dda") else "sinif"

    def gec(self, t: str) -> int:
        """Baştan kaç dönemin eldeki ilk belgesi, o dönemin kendi raporu değil: SEC'in sayısal kayıtları 2009'da başladı"""
        n = 0
        for L in self.donemler(t if t != "T" else "Q"):
            s = next((x for k in ("nis", "all", "assets", "cfo") for x in [self.surumler(k, L, "Q" if t == "T" else t)] if x), [])
            if s and tr.to_date(self.belge[s[0].d][2]).toordinal() - _son(L).toordinal() <= GEC:
                break
            n += 1
        return n

    def donemler(self, t: str) -> List[int]:
        """Gösterilebilecek dönemler. T: her yılın, son açıklanan çeyrekle aynı ayında biten 12 aylar."""
        if t == "Y":
            return self.yil
        if t == "Q":
            return self.cey
        v = set(self.cey)
        return [L for L in range(self.cey[-1] % 12 + self.cey[0] // 12 * 12, self.cey[-1] + 1, 12) if all(L - 3 * i in v for i in range(4))] if self.cey else []

    def _agir(self, k: str, taban: str, en_az: float) -> bool:
        """Kalem, bilinen son yılda tabanın en az bu kadarı mı?"""
        return next((x / y >= en_az for L in reversed(self.yil) for x, y in [(self.deger(k, L), self.deger(taban, L))] if x and y and y > 0), False)

    def banka(self) -> bool:
        """Ford'un da mevduatı ve primi var ama küçük: şirketin türünü ağırlığı belirler"""
        return bool(self.Y.get("nii")) and self._agir("deposits", "assets", 0.1)

    def sigorta(self) -> bool:
        return not self.banka() and self._agir("prem", "rev", 0.15)


# --- hüküm ----------------------------------------------------------------------------------------------------------------------
ESIK_MARJ, ESIK_PAY = 2.0, 5.0                                   # yüzde puan; %


class Hukum(NamedTuple):
    """Ekranda görünen dönemlerin tek bakışta söylediği; ekran bunları cümleye çevirir. Anılan her dönem tabloda da görünür. Yetmeyen veri None kalır."""
    kiyas: int                                                   # satışı bir yıl öncesiyle kıyaslanabilen dönem sayısı
    artan: int                                                   # bunların kaçında artmış
    buyume: Optional[float]                                      # yıllık ortalama satış büyümesi, %; çeyreklerde son çeyreğin bir yıl öncesine göre büyümesi
    marj: Optional[Tuple[int, float, int, float]]                # (ilk dönem, net marj %, son dönem, net marj %)
    pay: Optional[Tuple[int, float]]                             # (kaç yılda, pay sayısının değişimi %)
    kar_degisen: int                                             # net kârı ilk açıklanandan farklı dönem sayısı
    zarar: Tuple[int, int]                                       # (zarar edilen dönem, net kârı bilinen dönem)


def hukum(T: Tablo, ds: Sequence[int], t: str = "Y") -> Optional[Hukum]:
    """ds: ekranda görünen dönemler, eskiden yeniye. Bir yıl öncesiyle kıyaslanabilen üç dönem yoksa None."""
    al = lambda k, L: T.deger(k, L, t)
    kat = [b / a for L in ds for a, b in [(al("rev", L - 12), al("rev", L))] if a and a > 0 and b is not None]
    if len(kat) < 3:
        return None
    son = ds[-1]
    ayni = [L for L in ds if (son - L) % 12 == 0]                # çeyreklerde iki uç yılın aynı çeyreği olsun: mevsim, marjı değişmiş göstermesin
    marj = [(L, m) for L in ayni for m in [wfin.div(al("net", L), wfin._pos(al("rev", L)), 100)] if m is not None]
    pay = [(L, x) for L in ayni for x in [al("nd", L)] if x]
    net = [x for L in ds for x in [al("net", L)] if x is not None]
    p = "Q" if t == "Q" else "Y"
    surum = [T.surumler("nis", L, p) or T.surumler("all", L, p) for L in T.donemler(p) if L >= ds[0]]
    return Hukum(len(kat), sum(x > 1 for x in kat), (kat[-1] - 1) * 100 if t == "Q" else (math.prod(kat) ** (1 / len(kat)) - 1) * 100 if min(kat) > 0 else None,
                 marj[0] + marj[-1] if len(marj) > 1 and marj[-1][0] == son else None, (round((son - pay[0][0]) / 12), (pay[-1][1] / pay[0][1] - 1) * 100) if len(pay) > 3 and pay[-1][0] == son else None,
                 sum(len(s) > 1 and abs(s[-1].v - s[0].v) > 0.005 * abs(s[0].v) for s in surum), (sum(x < 0 for x in net), len(net)))


# --- alma ve saklama -------------------------------------------------------------------------------------------------------------
TTL, BEKLE = 7 * 86400, 12 * 3600
BRUTSUZ = ((1000, 1499), (2911, 2990), (4000, 4799), (4900, 4999), (6000, 6799))                      # SEC'in sanayi kodları: madencilik, petrol, taşımacılık, elektrik ve gaz, finans, gayrimenkul
_memo: Dict[str, Tuple[float, Tablo]] = {}


@functools.lru_cache(maxsize=1)
def _onceki() -> Dict[int, List[int]]:
    """Kayıt numarası değişen şirketlerin eski numaraları (Google → Alphabet): geçmiş eski numarada durur"""
    out: Dict[int, List[int]] = {}
    with open(paths.CONFIG / "sec_onceki.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault(int(r["cik"]), []).append(int(r["onceki"]))
    return out


def _al(c: int) -> dict:
    return coz([(n, sec.kalemler(n)) for n in (*_onceki().get(c, ()), c)]) or {}


def bekleyen(c: int, son: int, belge: Iterable[str]) -> Optional[edgar.Bildirim]:
    """Kurumun listesinde olup kalem dosyasına daha girmemiş yeni rapor (liste elde değilse None)"""
    x = cache.read(f"sec:dos:{c}")
    var = set(belge)
    return next((b for b in (edgar.Bildirim(*z) for z in (x[0]["d"] if x else ())) if b.tur in RAPOR and b.gun > son and b.no not in var), None)


def veri(sym: str, wait: float = 8.0) -> Tuple[Optional[Tablo], Optional[cache.Meta]]:
    """Şirketin tabloları; ABD'de kaydı yoksa ya da kalem dosyası boşsa None. Eldeki hemen döner; haftada bir, yeni rapor verilmişse yarım günde bir arkada yenilenir."""
    c = edgar.cik(sym)
    if not c:
        return None, None
    k = f"sec:tab{SURUM}:{c}"
    x = cache.read(k)
    ttl = BEKLE if x and x[0] and bekleyen(c, x[0]["belge"][-1][2], (b[0] for b in x[0]["belge"])) else TTL
    v, m = cache.get(k, ttl, lambda: _al(c), src="SEC", as_of=lambda v: tr.iso(v["belge"][-1][2]) if v else "", wait=wait)
    if not v:
        return None, m
    e = _memo.get(k)
    if not e or e[0] != m["fetched"]:
        if len(_memo) > 12:
            _memo.clear()
        e = _memo[k] = (m["fetched"], Tablo(v))
    d = cache.read(f"sec:dos:{c}")
    sic = int((d[0].get("sic") if d else "") or 0)
    e[1].brut = not any(a <= sic <= b for a, b in BRUTSUZ)
    return e[1], m


# --- wfin biçimi -----------------------------------------------------------------------------------------------------------------
def _w(T: Tablo, key: str, L: int, t: str, son: bool) -> Optional[float]:
    """wfin'in (Yahoo) tanımıyla kalem: borçta ve maddi duran varlıkta kiralama da vardır, hisse başı kâr net kâr ÷ dönem sonu payıdır"""
    g = lambda k: T.ham(k, L, t, son)
    d = lambda k: T.deger(k, L, t, son)
    kst, klt = _top(d("kvb"), _kira(g, True)), _top(d("uvb"), _kira(g, False))
    o = {"ppe": lambda: _top(g("ppe"), g("rou")), "debtst": lambda: kst, "debtlt": lambda: klt, "debt": lambda: _top(kst, klt), "netdebt": lambda: _fark(_top(kst, klt), d("cashst")), "ebit": lambda: _iki(d("pbt"), d("intexp") or 0), "norm": lambda: None,
         "eps": lambda: wfin.div(d("net"), d("n")), "opex": lambda: g("opex")}
    return o[key]() if key in o else d(key)


def wfin_bicimi(x: Any, son: bool = True) -> Optional[wfin.Fin]:
    """SEC tabloları wfin.Fin olarak: alan adları ve tanımlar bt/model/wfin.py'deki gibi, dönem sayısı yirmi yıla kadar. x: sembol ya da Tablo"""
    T = veri(x)[0] if isinstance(x, str) else x
    if T is None:
        return None
    ks = [k for k, _, _ in wfin.GELIR + wfin.BILANCO + wfin.NAKIT] + ["ebit"]
    out: Dict[str, Any] = {"ccy": T.ccy}
    for p, t, ds in (("A", "Y", T.yil), ("Q", "Q", T.cey), ("T", "T", T.donemler("T")[-1:])):
        out[p] = {}
        for k in ks:
            if p == "T" and k not in wfin.FLOW | {"ebit"}:
                continue
            q = {gun(L): v for L in ds for v in [_w(T, k, L, t, son)] if v is not None}
            if q:
                out[p][k] = q
    return wfin.Fin(out)
