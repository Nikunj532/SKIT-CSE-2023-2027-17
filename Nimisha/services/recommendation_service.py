import logging
import re
from typing import List, Optional, Tuple

from backend.schemas.scheme import Scheme
from backend.services.scheme_service import get_all_schemes, get_scheme_by_id
from Nimisha.schemas.profile import ProfileBase, ProfileResponse
from Nimisha.schemas.recommendation import (
    EligibilityCheckResult,
    EligibilityStatus,
    RecommendationResponse,
    SchemeEligibilityMatch,
)
from Nimisha.services.profile_service import ProfileService

logger = logging.getLogger("adhikar_setu.recommendation_service")


class RecommendationService:
    """
    Personalized Scheme Recommendation & Eligibility Engine.
    Evaluates citizen demographics, income, social category, and location
    against government scheme requirements to produce ranked, explainable recommendations.
    """

    def __init__(self, profile_service: Optional[ProfileService] = None):
        self.profile_service = profile_service or ProfileService()

    @staticmethod
    def _extract_income_ceiling(scheme: Scheme, citizen_category: str) -> Optional[float]:
        """
        Parses income ceilings from scheme eligibility text and specific known rules.
        Prioritizes explicit eligibility criteria over description text so benefit
        amounts are not misread as income caps.
        """
        elig_text = " ".join(scheme.eligibility).lower()
        full_text = f"{elig_text} {scheme.description} {scheme.name}".lower()

        # Specific known state/central scheme thresholds
        if scheme.scheme_id == "sch_devnarayan_sc" or "devnarayan" in full_text:
            return 250000.0

        if scheme.scheme_id == "sch_post_matric_scholarship" or "post-matric" in full_text:
            cat_upper = citizen_category.upper()
            if "OBC" in cat_upper:
                return 150000.0
            return 250000.0

        # Search eligibility statements first, then income-contextualized description
        candidates = [elig_text]
        if any(k in full_text for k in ("income", "earning", "salary", "annual", "ceiling", "bpl")):
            candidates.append(full_text)

        for text_block in candidates:
            if not text_block:
                continue
            lakh_match = re.search(
                r'(?:income[^.\n]{0,40}?)?(?:rs\.?|inr)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:lakh|lakhs)',
                text_block,
            )
            if lakh_match:
                if text_block is elig_text or any(
                    kw in text_block[max(0, lakh_match.start() - 50):lakh_match.end() + 25]
                    for kw in ("income", "ceiling", "exceed", "below", "less than", "annual", "family")
                ):
                    try:
                        return float(lakh_match.group(1)) * 100000.0
                    except ValueError:
                        pass

            num_match = re.search(r'(?:rs\.?|inr)\s*([0-9]{1,2}(?:,[0-9]{2,3})+)', text_block)
            if num_match:
                if text_block is elig_text or any(
                    kw in text_block[max(0, num_match.start() - 50):num_match.end() + 25]
                    for kw in ("income", "ceiling", "exceed", "below", "less than", "annual", "family")
                ):
                    try:
                        return float(num_match.group(1).replace(",", ""))
                    except ValueError:
                        pass

        return None

    @staticmethod
    def _extract_age_bounds(scheme: Scheme) -> Tuple[Optional[int], Optional[int]]:
        """
        Extracts explicit minimum and maximum age requirements (in years)
        from scheme eligibility rules and description.
        """
        search_text = " ".join(scheme.eligibility + [scheme.description, scheme.name]).lower()

        # Range patterns: "between 18 and 40 years", "18 to 35 years", "aged 18-60"
        range_patterns = [
            r'(?:aged?|age\s*(?:group|limit|between)?\s*:?\s*)?between\s+(\d{1,3})\s+(?:and|to|-)\s+(\d{1,3})\s*(?:years?|yrs?)',
            r'(?:aged?|age\s*(?:group|limit)?\s*:?\s*)(\d{1,3})\s*(?:to|-)\s*(\d{1,3})\s*(?:years?|yrs?)',
            r'(\d{1,3})\s*(?:to|-)\s*(\d{1,3})\s*(?:years?\s+of\s+age|yrs?\s+old)',
        ]
        for pat in range_patterns:
            m = re.search(pat, search_text)
            if m:
                low, high = int(m.group(1)), int(m.group(2))
                if 0 <= low <= high <= 120:
                    return low, high

        min_age: Optional[int] = None
        max_age: Optional[int] = None

        min_patterns = [
            r'(?:minimum\s+age(?:\s+of)?|at\s+least|aged?\s+above|above|not\s+less\s+than)\s+(\d{1,3})\s*(?:years?|yrs?)',
            r'(\d{1,3})\s*(?:\+\s*(?:years?|yrs?)|(?:years?|yrs?)\s*(?:or|and)\s*above|(?:years?|yrs?)\s+of\s+age\s+or\s+more)',
            r'senior\s+citizens?\s*(?:\(|aged?\s*)?(\d{2})\s*\+?',
        ]
        for pat in min_patterns:
            m = re.search(pat, search_text)
            if m:
                val = int(m.group(1))
                if 0 <= val <= 120:
                    min_age = val
                    break

        max_patterns = [
            r'(?:maximum\s+age(?:\s+of)?|below|under|not\s+exceeding|up\s*to)\s+(\d{1,3})\s*(?:years?\s+of\s+age|yrs?\s+of\s+age|years?\s+old)',
            r'age\s*(?:limit|ceiling)?\s*(?:below|under|up\s*to|not\s+more\s+than|<=?)\s*(\d{1,3})\s*(?:years?|yrs?)?',
        ]
        for pat in max_patterns:
            m = re.search(pat, search_text)
            if m:
                val = int(m.group(1))
                if 0 <= val <= 120:
                    max_age = val
                    break

        return min_age, max_age

    @staticmethod
    def _extract_gender_requirement(scheme: Scheme) -> Optional[str]:
        """
        Detects explicit single-gender restrictions in scheme eligibility or title.
        Returns 'female', 'male', or None if open to all genders.
        """
        search_text = " ".join(scheme.eligibility + [scheme.name, scheme.description]).lower()

        female_patterns = (
            r'\bwomen\s+only\b',
            r'\bfemale\s+(?:only|applicants?|candidates?|students?|citizens?)\b',
            r'\bgirl\s+child(?:ren)?\b',
            r'\bwidows?\b',
            r'\bpregnant\s+women\b',
            r'\blactating\s+mothers?\b',
            r'\bmahila\s+only\b',
        )
        if any(re.search(pat, search_text) for pat in female_patterns):
            return "female"

        if re.search(r'\bmale\s+only\b', search_text):
            return "male"

        return None

    def evaluate_scheme_eligibility(
        self,
        profile: ProfileBase,
        scheme: Scheme
    ) -> SchemeEligibilityMatch:
        """
        Evaluates a single scheme against a citizen profile and produces
        structured eligibility determination with explainable criteria breakdown.
        """
        score = 0.0
        matched: List[str] = []
        missing: List[str] = []
        hard_disqualified = False

        scheme_text = (
            f"{scheme.name} {scheme.description} {scheme.category} "
            f"{' '.join(scheme.eligibility)} {' '.join(scheme.benefits)}"
        ).lower()

        # -------------------------------------------------------------
        # 1. Geographic Alignment (Weight: 25 points)
        # -------------------------------------------------------------
        scheme_state = (scheme.state or "Central").strip()
        scheme_state_lower = scheme_state.lower()
        citizen_state_lower = profile.state.strip().lower()

        is_national = scheme_state_lower in ("central", "all", "all india", "national")
        if is_national:
            score += 25.0
            matched.append(f"Scheme is centrally sponsored and accessible across all states including {profile.state}")
        elif scheme_state_lower == citizen_state_lower:
            score += 25.0
            matched.append(f"Resident of {profile.state} matches scheme jurisdiction")
        else:
            missing.append(f"Scheme is restricted to {scheme_state}; citizen resides in {profile.state}")
            hard_disqualified = True

        # -------------------------------------------------------------
        # 2. Income Constraint Evaluation (Weight: 25 points)
        # -------------------------------------------------------------
        income_ceiling = self._extract_income_ceiling(scheme, profile.category)
        if income_ceiling is not None:
            if profile.income <= income_ceiling:
                score += 25.0
                matched.append(
                    f"Annual income ₹{profile.income:,.0f} satisfies scheme income ceiling of ₹{income_ceiling:,.0f}"
                )
            else:
                missing.append(
                    f"Annual income ₹{profile.income:,.0f} exceeds maximum ceiling of ₹{income_ceiling:,.0f}"
                )
                hard_disqualified = True
        else:
            # Scheme has no explicit upper ceiling cap
            if profile.income <= 500000.0:
                score += 25.0
                matched.append("Income profile qualifies under standard public welfare criteria")
            else:
                score += 15.0
                matched.append("Scheme has universal or broad eligibility criteria without strict income ceiling")

        # -------------------------------------------------------------
        # 3. Target Domain & Occupation Alignment (Weight: 30 points)
        # -------------------------------------------------------------
        occ_lower = profile.occupation.strip().lower()
        cat_lower = scheme.category.strip().lower()

        if occ_lower in ("student", "learner"):
            if "education" in cat_lower or any(w in scheme_text for w in ("scholarship", "study", "student", "gurukul", "school")):
                score += 30.0
                matched.append("Citizen occupation 'Student' strongly aligns with education and academic welfare objectives")
            else:
                score += 12.0
                matched.append("Broad welfare scheme applicable to student household")
        elif occ_lower in ("farmer", "cultivator", "agriculture", "kisan"):
            if "agriculture" in cat_lower or any(w in scheme_text for w in ("farmer", "kisan", "cultivable", "landholding")):
                score += 30.0
                matched.append("Occupation 'Farmer' qualifies for agricultural subsidy and direct income support")
            else:
                score += 15.0
                matched.append("Broad household scheme accessible to farmer families")
        elif occ_lower in ("artisan", "craftsman", "weaver"):
            if any(w in scheme_text for w in ("artisan", "vishwakarma", "handicraft", "skill")):
                score += 30.0
                matched.append("Occupation qualifies for artisanal and skill-development schemes")
            else:
                score += 15.0
        elif occ_lower in ("worker", "labour", "daily wage", "contractual"):
            if any(w in scheme_text for w in ("worker", "labour", "shramik", "unorganised", "contractual")):
                score += 30.0
                matched.append("Worker employment category qualifies for labor and social security benefits")
            else:
                score += 15.0
        else:
            # Broad citizen occupations
            if cat_lower in ("health", "housing", "social welfare"):
                score += 25.0
                matched.append(f"Scheme category '{scheme.category}' serves universal citizen households regardless of trade")
            else:
                score += 15.0

        # If agricultural scheme requires landholding and citizen is student/unrelated
        if ("landholding" in scheme_text or "kisan" in scheme_text) and occ_lower not in (
            "farmer", "cultivator", "agriculture", "kisan"
        ):
            missing.append("Requires cultivable agricultural landholding ownership (e.g. Khatauni)")

        # -------------------------------------------------------------
        # 4. Social Category & Reserved Groups (Weight: 20 points)
        # -------------------------------------------------------------
        citizen_cat_upper = profile.category.strip().upper()
        scheme_mentions_sc_st = bool(
            re.search(r'\b(?:sc/st|sc|st|scheduled castes?|scheduled tribes?)\b', scheme_text)
        )
        scheme_mentions_obc = "obc" in scheme_text or "backward" in scheme_text

        if scheme.scheme_id == "sch_devnarayan_sc":
            # Designated for Special Backward Classes (Gujjar, Raika, etc.)
            if citizen_cat_upper in ("OBC", "SBC", "SC", "ST"):
                score += 20.0
                matched.append(f"Social category '{profile.category}' meets backward classes priority criteria")
            else:
                missing.append("Designated primarily for Special Backward Classes (e.g. Gujjar, Raika, Gadaria)")
                score += 5.0
        elif scheme.scheme_id == "sch_post_matric_scholarship":
            if citizen_cat_upper in ("SC", "ST", "OBC"):
                score += 20.0
                matched.append(f"Citizen social category '{profile.category}' meets scholarship reservation criteria")
            else:
                missing.append("Restricted to SC, ST, and OBC category students")
                hard_disqualified = True
        elif scheme_mentions_sc_st or scheme_mentions_obc:
            if citizen_cat_upper in ("SC", "ST", "OBC", "EWS"):
                score += 20.0
                matched.append(f"Category '{profile.category}' qualifies under designated affirmative action criteria")
            else:
                score += 10.0
                matched.append("General category applicant eligible under standard open provisions")
        else:
            # Universal social category
            score += 20.0
            matched.append("Scheme open to citizens across all social categories")

        # -------------------------------------------------------------
        # 5. Age & Gender Eligibility Verification
        # -------------------------------------------------------------
        min_age, max_age = self._extract_age_bounds(scheme)
        if min_age is not None or max_age is not None:
            age_ok = True
            if min_age is not None and profile.age < min_age:
                age_ok = False
                missing.append(
                    f"Applicant age ({profile.age}) is below the minimum age requirement of {min_age} years"
                )
            if max_age is not None and profile.age > max_age:
                age_ok = False
                missing.append(
                    f"Applicant age ({profile.age}) exceeds the maximum age limit of {max_age} years"
                )
            if age_ok:
                score += 10.0
                if min_age is not None and max_age is not None:
                    matched.append(f"Age {profile.age} falls within eligible range ({min_age}–{max_age} years)")
                elif min_age is not None:
                    matched.append(f"Age {profile.age} meets minimum age requirement ({min_age}+ years)")
                else:
                    matched.append(f"Age {profile.age} satisfies upper age limit (up to {max_age} years)")
            else:
                hard_disqualified = True

        gender_req = self._extract_gender_requirement(scheme)
        if gender_req is not None:
            citizen_gender = profile.gender.strip().lower()
            if citizen_gender == gender_req:
                score += 5.0
                matched.append(f"Gender '{profile.gender}' matches scheme target criteria")
            else:
                missing.append(f"Scheme is restricted to {gender_req} applicants")
                hard_disqualified = True

        # -------------------------------------------------------------
        # 6. Disability & Special Inclusions
        # -------------------------------------------------------------
        if profile.disability_status and profile.disability_status.strip().lower() in ("yes", "true", "1"):
            if "disability" in scheme_text or "divyang" in scheme_text:
                score += 10.0
                matched.append("Disability status qualifies citizen for targeted assistance")

        # Cap score between 0.0 and 100.0
        final_score = min(100.0, max(0.0, round(score, 1)))

        # Determine eligibility status
        if hard_disqualified or final_score < 40.0:
            is_eligible = False
            status = EligibilityStatus.INELIGIBLE
            reason = (
                f"Currently ineligible due to criteria restrictions "
                f"({missing[0] if missing else 'criteria not met'})."
            )
        elif final_score >= 70.0 and len(missing) == 0:
            is_eligible = True
            status = EligibilityStatus.ELIGIBLE
            reason = (
                f"Highly recommended: {profile.name} satisfies state residency, income threshold, "
                f"and {profile.occupation.lower()} profile requirements."
            )
        else:
            is_eligible = True
            status = EligibilityStatus.CONDITIONALLY_ELIGIBLE
            reason = (
                f"Conditionally eligible (score {final_score:.0f}%): requires documentation verification "
                f"({missing[0] if missing else 'subject to document review'})."
            )

        return SchemeEligibilityMatch(
            scheme_id=scheme.scheme_id,
            name=scheme.name,
            category=scheme.category,
            state=scheme.state,
            ministry=scheme.ministry,
            official_url=scheme.official_url,
            is_eligible=is_eligible,
            match_score=final_score,
            eligibility_status=status,
            matched_criteria=matched,
            missing_criteria=missing,
            recommendation_reason=reason,
            benefits_summary=scheme.benefits,
        )

    def recommend_for_profile(
        self,
        profile: ProfileBase,
        min_score: float = 40.0,
        category: Optional[str] = None,
        limit: int = 10,
        profile_id: Optional[str] = None,
        schemes: Optional[List[Scheme]] = None,
    ) -> RecommendationResponse:
        """
        Evaluates all available schemes against a given citizen profile
        and returns personalized, ranked recommendations.
        """
        all_schemes = schemes if schemes is not None else get_all_schemes()
        evaluated_matches: List[SchemeEligibilityMatch] = []

        for scheme in all_schemes:
            if category and category.strip():
                if category.strip().lower() not in scheme.category.lower():
                    continue

            match = self.evaluate_scheme_eligibility(profile, scheme)
            if match.is_eligible and match.match_score >= min_score:
                evaluated_matches.append(match)

        # Sort by match score descending, then by name
        evaluated_matches.sort(key=lambda m: (-m.match_score, m.name))

        paged_recommendations = evaluated_matches[:limit]

        return RecommendationResponse(
            profile_id=profile_id,
            citizen_name=profile.name,
            state=profile.state,
            category=profile.category,
            occupation=profile.occupation,
            total_recommended=len(evaluated_matches),
            total_evaluated=len(all_schemes),
            recommendations=paged_recommendations,
        )

    def recommend_for_stored_profile(
        self,
        profile: ProfileResponse,
        min_score: float = 40.0,
        category: Optional[str] = None,
        limit: int = 10,
    ) -> RecommendationResponse:
        """
        Generates personalized scheme recommendations from an already-loaded
        ProfileResponse object without performing a duplicate database lookup.
        """
        profile_base = ProfileBase(
            name=profile.name,
            age=profile.age,
            gender=profile.gender,
            state=profile.state,
            district=profile.district,
            income=profile.income,
            occupation=profile.occupation,
            category=profile.category,
            disability_status=profile.disability_status,
            qualification=profile.qualification,
        )

        return self.recommend_for_profile(
            profile=profile_base,
            min_score=min_score,
            category=category,
            limit=limit,
            profile_id=profile.profile_id,
        )

    def recommend_by_profile_id(
        self,
        profile_id: str,
        min_score: float = 40.0,
        category: Optional[str] = None,
        limit: int = 10,
    ) -> Optional[RecommendationResponse]:
        """
        Fetches an existing profile by ID and returns personalized scheme recommendations.
        """
        profile = self.profile_service.get_profile(profile_id)
        if not profile:
            return None

        return self.recommend_for_stored_profile(
            profile=profile,
            min_score=min_score,
            category=category,
            limit=limit,
        )

    def check_scheme_eligibility(
        self,
        profile: ProfileBase,
        scheme_id: str,
    ) -> Optional[EligibilityCheckResult]:
        """
        Evaluates eligibility for one specific scheme against a citizen profile.
        """
        scheme = get_scheme_by_id(scheme_id)
        if not scheme:
            return None

        match = self.evaluate_scheme_eligibility(profile, scheme)
        return EligibilityCheckResult(
            scheme_id=match.scheme_id,
            scheme_name=match.name,
            is_eligible=match.is_eligible,
            eligibility_status=match.eligibility_status,
            match_score=match.match_score,
            matched_criteria=match.matched_criteria,
            missing_criteria=match.missing_criteria,
            recommendation_reason=match.recommendation_reason,
        )
