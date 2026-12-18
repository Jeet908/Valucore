"""Certificate IDs must be unique per job and dataset, not shared by every ERP pack."""
from financial_engine.audit.provenance import build_provenance_ledger, compute_merkle_root

ERP_MAPPING = {"provider": "tally", "format": "ERP_TRIAL_BALANCE"}


def _erp_chain(job_id, tb, name="Acme Pvt Ltd"):
    return build_provenance_ledger(job_id=job_id, raw_input=tb, coa_mapping=ERP_MAPPING,
                                   model_data={"enterprise_name": name, "provider": "tally"},
                                   invariant_status={"all_passed": True, "overall_status": "PASSED",
                                                     "max_discrepancy": 0.0})


def test_two_erp_packs_with_default_lineage_get_different_ids():
    a = _erp_chain("job-a", {"cash": 10})
    b = _erp_chain("job-b", {"cash": 99}, name="Other Ltd")
    assert a.stage_4_merkle_root_sha256 != b.stage_4_merkle_root_sha256


def test_same_data_in_another_job_gets_a_different_id():
    assert (_erp_chain("job-a", {"cash": 10}).stage_4_merkle_root_sha256
            != _erp_chain("job-b", {"cash": 10}).stage_4_merkle_root_sha256)


def test_the_id_is_not_the_root_of_the_default_lineage_alone():
    chain = _erp_chain("job-a", {"cash": 10})
    assert chain.stage_4_merkle_root_sha256 != compute_merkle_root([n.node_sha256 for n in chain.lineage_nodes])


def test_the_id_is_reproducible_and_self_verifies():
    a, b = _erp_chain("job-a", {"cash": 10}), _erp_chain("job-a", {"cash": 10})
    assert a.stage_4_merkle_root_sha256 == b.stage_4_merkle_root_sha256
    assert a.verify_integrity()["merkle_root_valid"] is True


def test_a_certificate_issued_before_the_change_still_verifies():
    chain = _erp_chain("job-a", {"cash": 10})
    chain.stage_4_merkle_root_sha256 = compute_merkle_root([n.node_sha256 for n in chain.lineage_nodes])
    assert chain.verify_integrity()["merkle_root_valid"] is True


def test_a_tampered_root_fails():
    chain = _erp_chain("job-a", {"cash": 10})
    chain.stage_4_merkle_root_sha256 = "0" * 64
    assert chain.verify_integrity()["merkle_root_valid"] is False
