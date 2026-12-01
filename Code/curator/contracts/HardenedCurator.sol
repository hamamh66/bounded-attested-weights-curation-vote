// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

interface IAsset { function mint(address to, uint256 id, bytes32 cid) external; }

/// @title Asset registry whose only minter is the curator contract.
contract CuratedAsset is IAsset {
    address public immutable curator;
    mapping(uint256 => address) public ownerOf;
    mapping(uint256 => bytes32) public cidOf;
    error NotCurator();
    constructor(address curator_) { curator = curator_; }
    function mint(address to, uint256 id, bytes32 cid) external {
        if (msg.sender != curator) revert NotCurator();
        ownerOf[id] = to; cidOf[id] = cid;
    }
}

/// @title Curation vote with contract-computed bounds on attested weights.
/// @notice Commit-reveal ballots; weights attested by a replica quorum under a Merkle root and clipped by the contract
///         to [omega, 1] for established curators and [0, kappa] for the others; a ballot can be revealed without any
///         proof at the lowest admissible weight; every decided ballot is settled before its curator votes again.
///         With `proofGated` set the contract reproduces the earlier design used as a comparison: a reveal needs a
///         proof, settlement is left to the curator, and the record is a single average.
contract HardenedCurator {
    uint16 internal constant BPS = 10_000;
    uint256 public constant MAX_PENDING = 32;

    enum Status { None, Open, Approved, Rejected, Escalated }

    struct Proposal {
        address proposer; uint64 commitEnd; uint64 revealEnd; Status status;
        bool attested; bool risk; bool finalDecision; bool decided;
        bytes32 cid; bytes32 weightsRoot; uint128 wYes; uint128 wTot;
    }
    struct Curator { uint96 stake; uint32 cntA; uint32 cntR; uint16 ew; uint16 ewA; uint16 ewR; bool active; }
    struct Config {
        uint16 omegaBps; uint16 kappaBps; uint16 muBps; uint32 lMin; uint32 lRej; uint96 reward; uint96 slash;
        uint64 commitBlocks; uint64 revealBlocks; bool proofGated; bool rewardEstablishedOnly;
    }

    uint16 public immutable omegaBps; uint16 public immutable kappaBps; uint16 public immutable muBps;
    uint32 public immutable lMin; uint32 public immutable lRej; uint96 public immutable reward; uint96 public immutable slash;
    uint64 public immutable commitBlocks; uint64 public immutable revealBlocks;
    bool public immutable proofGated; bool public immutable rewardEstablishedOnly;
    address public immutable admin; uint256 public immutable quorum;
    IAsset public asset;

    mapping(address => bool) public isReplica;
    mapping(uint256 => Proposal) public proposals;
    mapping(address => Curator) public curators;
    mapping(uint256 => mapping(address => bytes32)) public commitments;
    mapping(uint256 => mapping(address => uint8)) public revealed;      // 0 none, 1 reject, 2 approve
    mapping(uint256 => mapping(address => bool)) public settled;
    mapping(address => uint256[]) internal pending;
    mapping(address => uint256) public credit;
    uint256 public nextId = 1;

    event Submitted(uint256 indexed id, address indexed proposer);
    event Attested(uint256 indexed id, bytes32 root, bool risk);
    event Committed(uint256 indexed id, address indexed who);
    event Revealed(uint256 indexed id, address indexed who, uint8 vote, uint16 weight, bool withProof);
    event Decided(uint256 indexed id, Status status);
    event Settled(uint256 indexed id, address indexed who, bool ok, bool credited);

    error BadPhase(); error NotActive(); error AlreadyDone(); error BadCommitment(); error NotAttested(); error BadProof();
    error BadQuorum(); error TooManyPending(); error NotAdmin(); error ProofRequired(); error NotAllowed(); error AssetSet();

    /// @param replicas the 3f+1 attesting replicas; an attestation needs 2f+1 of their signatures
    constructor(Config memory c, address admin_, address[] memory replicas) {
        omegaBps = c.omegaBps; kappaBps = c.kappaBps; muBps = c.muBps; lMin = c.lMin; lRej = c.lRej;
        reward = c.reward; slash = c.slash; commitBlocks = c.commitBlocks; revealBlocks = c.revealBlocks;
        proofGated = c.proofGated; rewardEstablishedOnly = c.rewardEstablishedOnly; admin = admin_;
        for (uint256 i; i < replicas.length; ++i) isReplica[replicas[i]] = true;
        quorum = 2 * ((replicas.length - 1) / 3) + 1;
    }

    function setAsset(IAsset a) external { if (msg.sender != admin) revert NotAdmin(); if (address(asset) != address(0)) revert AssetSet(); asset = a; }

    function join() external payable { Curator storage c = curators[msg.sender]; c.stake += uint96(msg.value); c.active = true; }

    function pendingCount(address who) external view returns (uint256) { return pending[who].length; }

    // ------------------------------------------------------------------ record
    /// @notice Established status, computed from the contract's own record only.
    function established(address a) public view returns (bool) {
        Curator storage c = curators[a];
        if (c.cntA + c.cntR < lMin) return false;
        if (proofGated) return c.ew >= muBps;                               // single average (earlier design)
        return c.cntR >= lRej && c.ewA >= muBps && c.ewR >= muBps;        // class-balanced record
    }

    /// @notice Contract-enforced bounds: established curators in [omega, 1], the others in [0, kappa].
    function _clip(address a, uint16 w) internal view returns (uint16 r) {
        if (w > BPS) w = BPS;
        if (established(a)) r = w < omegaBps ? omegaBps : w;
        else r = w > kappaBps ? kappaBps : w;
    }

    // ------------------------------------------------------------------ voting
    function submit(bytes32 cid) external returns (uint256 id) {
        id = nextId++;
        Proposal storage p = proposals[id];
        p.proposer = msg.sender; p.cid = cid; p.status = Status.Open;
        p.commitEnd = uint64(block.number) + commitBlocks; p.revealEnd = p.commitEnd + revealBlocks;
        emit Submitted(id, msg.sender);
    }

    /// @notice First attestation signed by a quorum of distinct replicas (signers in ascending address order).
    function attest(uint256 id, bytes32 root, bool risk, bytes[] calldata sigs) external {
        Proposal storage p = proposals[id];
        if (p.status != Status.Open || block.number > p.commitEnd) revert BadPhase();
        if (p.attested) revert AlreadyDone();
        bytes32 digest = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32",
            keccak256(abi.encode(address(this), block.chainid, id, root, risk))));
        address last; uint256 n;
        for (uint256 i; i < sigs.length; ++i) {
            address s = _recover(digest, sigs[i]);
            if (s <= last || !isReplica[s]) revert BadQuorum();
            last = s; ++n;
        }
        if (n < quorum) revert BadQuorum();
        p.weightsRoot = root; p.risk = risk; p.attested = true;
        emit Attested(id, root, risk);
    }

    function commit(uint256 id, bytes32 c) external {
        Proposal storage p = proposals[id];
        if (p.status != Status.Open || block.number > p.commitEnd) revert BadPhase();
        if (!curators[msg.sender].active) revert NotActive();
        if (commitments[id][msg.sender] != bytes32(0)) revert AlreadyDone();
        if (!proofGated) { _settlePending(msg.sender); if (pending[msg.sender].length >= MAX_PENDING) revert TooManyPending(); }
        commitments[id][msg.sender] = c;
        pending[msg.sender].push(id);
        emit Committed(id, msg.sender);
    }

    /// @notice Reveal with the attested weight and its Merkle proof.
    function reveal(uint256 id, uint8 vote, bytes32 salt, uint16 weightBps, bytes32[] calldata proof) external {
        Proposal storage p = proposals[id];
        _checkReveal(p, id, vote, salt);
        if (!p.attested) revert NotAttested();
        bytes32 leaf = keccak256(bytes.concat(keccak256(abi.encode(id, msg.sender, weightBps))));
        if (!_verify(proof, p.weightsRoot, leaf)) revert BadProof();
        _count(p, id, vote, weightBps, true);
    }

    /// @notice Reveal without a proof, at the lowest admissible attested weight (0 before clipping).
    function revealDefault(uint256 id, uint8 vote, bytes32 salt) external {
        if (proofGated) revert ProofRequired();
        Proposal storage p = proposals[id];
        _checkReveal(p, id, vote, salt);
        _count(p, id, vote, 0, false);
    }

    function _checkReveal(Proposal storage p, uint256 id, uint8 vote, bytes32 salt) internal view {
        if (p.status != Status.Open || block.number <= p.commitEnd || block.number > p.revealEnd) revert BadPhase();
        if (revealed[id][msg.sender] != 0) revert AlreadyDone();
        if (vote != 1 && vote != 2) revert BadCommitment();
        if (keccak256(abi.encode(address(this), block.chainid, id, msg.sender, vote, salt)) != commitments[id][msg.sender]) revert BadCommitment();
    }

    function _count(Proposal storage p, uint256 id, uint8 vote, uint16 weightBps, bool withProof) internal {
        if (!proofGated) _settlePending(msg.sender);            // the record behind the bounds is up to date
        uint16 w = _clip(msg.sender, weightBps);
        revealed[id][msg.sender] = vote;
        p.wTot += w;
        if (vote == 2) p.wYes += w;
        emit Revealed(id, msg.sender, vote, w, withProof);
    }

    /// @notice Automatic approval needs an attestation with a clear risk flag; automatic rejection does not.
    function finalize(uint256 id) external {
        Proposal storage p = proposals[id];
        if (p.status != Status.Open || block.number <= p.revealEnd) revert BadPhase();
        Status s; uint256 y = p.wYes; uint256 z = p.wTot;
        if (z == 0) s = Status.Escalated;
        else if (3 * y >= 2 * z && p.attested && !p.risk) s = Status.Approved;
        else if (3 * y <= z) s = Status.Rejected;
        else s = Status.Escalated;
        p.status = s;
        emit Decided(id, s);
        if (s == Status.Approved) { p.finalDecision = true; p.decided = true; asset.mint(p.proposer, id, p.cid); }
        else if (s == Status.Rejected) { p.decided = true; }
    }

    /// @notice The administrator decides an escalated proposal.
    function resolve(uint256 id, bool approve) external {
        if (msg.sender != admin) revert NotAdmin();
        Proposal storage p = proposals[id];
        if (p.status != Status.Escalated) revert BadPhase();
        p.status = approve ? Status.Approved : Status.Rejected; p.finalDecision = approve; p.decided = true;
        emit Decided(id, p.status);
        if (approve) asset.mint(p.proposer, id, p.cid);
    }

    // ------------------------------------------------------------------ settlement
    /// @notice Settles one decided ballot. Anyone may call it, except in the earlier design, where only the curator can.
    function settle(uint256 id, address who) external {
        if (proofGated && msg.sender != who) revert NotAllowed();
        if (!proposals[id].decided || commitments[id][who] == bytes32(0)) revert BadPhase();
        if (!settled[id][who]) _settle(id, who);
    }

    function _settlePending(address who) internal {
        uint256[] storage q = pending[who];
        uint256 i;
        while (i < q.length) {
            uint256 id = q[i];
            if (proposals[id].decided) {
                if (!settled[id][who]) _settle(id, who);
                q[i] = q[q.length - 1]; q.pop();
            } else { ++i; }
        }
    }

    function _settle(uint256 id, address who) internal {
        Proposal storage p = proposals[id];
        settled[id][who] = true;
        Curator storage c = curators[who];
        bool wasEstablished = established(who);
        uint8 v = revealed[id][who];
        bool ok = v != 0 && ((v == 2) == p.finalDecision);       // an unrevealed commitment counts as disagreement
        uint256 target = ok ? BPS : 0;
        uint32 total = c.cntA + c.cntR + 1;
        c.ew = _step(c.ew, target, total < lMin ? total : lMin);
        if (p.finalDecision) { c.cntA += 1; c.ewA = _step(c.ewA, target, c.cntA < lMin ? c.cntA : lMin); }
        else                 { c.cntR += 1; c.ewR = _step(c.ewR, target, c.cntR < lMin ? c.cntR : lMin); }
        bool credited;
        if (ok) { if (!rewardEstablishedOnly || wasEstablished) { credit[who] += reward; credited = true; } }
        else { uint96 s = c.stake < slash ? c.stake : slash; c.stake -= s; }
        emit Settled(id, who, ok, credited);
    }

    /// @notice Pull payment of accumulated rewards.
    function withdraw() external {
        uint256 a = credit[msg.sender]; credit[msg.sender] = 0;
        (bool s, ) = msg.sender.call{value: a}(""); require(s);
    }

    receive() external payable {}

    // ------------------------------------------------------------------ helpers
    function _step(uint16 cur, uint256 target, uint32 n) internal pure returns (uint16) {
        if (target >= cur) return uint16(cur + (target - cur) / n);
        return uint16(cur - (cur - target) / n);
    }

    function _verify(bytes32[] calldata proof, bytes32 root, bytes32 leaf) internal pure returns (bool) {
        bytes32 h = leaf;
        for (uint256 i; i < proof.length; ++i) {
            bytes32 s = proof[i];
            h = h < s ? keccak256(abi.encodePacked(h, s)) : keccak256(abi.encodePacked(s, h));
        }
        return h == root;
    }

    function _recover(bytes32 digest, bytes calldata sig) internal pure returns (address) {
        if (sig.length != 65) return address(0);
        bytes32 r; bytes32 s; uint8 v;
        assembly { r := calldataload(sig.offset) s := calldataload(add(sig.offset, 32)) v := byte(0, calldataload(add(sig.offset, 64))) }
        return ecrecover(digest, v, r, s);
    }
}
