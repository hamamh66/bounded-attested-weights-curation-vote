// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @title Settlement harness for the reward rule "credit only established accounts".
/// @notice Reproduces the settlement path of the curator contract (record update, reward, slash) as printed in the
///         Supplementary Material, with one switch: when `rewardEstablishedOnly` is true, a matching ballot is credited
///         only if its account was established before the ballot was settled. Disagreeing ballots are slashed in both
///         modes. The harness isolates the settlement rule; it has no ballots, tally or attestation.
contract RecordHarness {
    uint16 internal constant BPS = 10_000;

    struct Curator { uint96 stake; uint32 cntA; uint32 cntR; uint16 ew; uint16 ewA; uint16 ewR; }

    uint32 public immutable lMin;
    uint32 public immutable lRej;
    uint16 public immutable muBps;
    uint96 public immutable reward;
    uint96 public immutable slash;
    bool   public immutable rewardEstablishedOnly;

    mapping(address => Curator) public curators;
    mapping(address => uint256) public credit;

    event Settled(address indexed who, bool ok, bool credited);

    constructor(uint32 lMin_, uint32 lRej_, uint16 muBps_, uint96 reward_, uint96 slash_, bool estOnly_) {
        lMin = lMin_; lRej = lRej_; muBps = muBps_; reward = reward_; slash = slash_; rewardEstablishedOnly = estOnly_;
    }

    function setStake(address who, uint96 amount) external { curators[who].stake = amount; }

    /// @notice Class-balanced record: enough settled ballots, enough of them on rejected proposals, and agreement
    ///         at or above mu on each class.
    function established(address a) public view returns (bool) {
        Curator storage c = curators[a];
        return c.cntA + c.cntR >= lMin && c.cntR >= lRej && c.ewA >= muBps && c.ewR >= muBps;
    }

    /// @param vote 0 = unrevealed, 1 = reject, 2 = approve
    function settle(address who, uint8 vote, bool finalDecision) external {
        Curator storage c = curators[who];
        bool wasEstablished = established(who);
        bool ok = vote != 0 && ((vote == 2) == finalDecision);   // an unrevealed commitment counts as disagreement
        uint256 target = ok ? BPS : 0;
        uint32 total = c.cntA + c.cntR + 1;
        c.ew = _step(c.ew, target, total < lMin ? total : lMin);
        if (finalDecision) { c.cntA += 1; c.ewA = _step(c.ewA, target, c.cntA < lMin ? c.cntA : lMin); }
        else               { c.cntR += 1; c.ewR = _step(c.ewR, target, c.cntR < lMin ? c.cntR : lMin); }
        bool credited;
        if (ok) {
            if (!rewardEstablishedOnly || wasEstablished) { credit[who] += reward; credited = true; }
        } else {
            uint96 s = c.stake < slash ? c.stake : slash; c.stake -= s;
        }
        emit Settled(who, ok, credited);
    }

    /// @dev m <- m + (x - m) / n in integer basis points, truncated toward zero.
    function _step(uint16 cur, uint256 target, uint32 n) internal pure returns (uint16) {
        if (target >= cur) return uint16(cur + (target - cur) / n);
        return uint16(cur - (cur - target) / n);
    }
}
