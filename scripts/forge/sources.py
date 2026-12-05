"""Forge sources."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import argparse
import os
import re

from . import CLI_PATH, verify_sources
from . import detached_contract as _detached_contract
from . import handoff_wire as _handoff_wire
from . import models as _models
from . import policy as _policy
from . import secure_io as _secure_io
from . import storage as _storage

# BEGIN TEST MANIFEST
TEST_MANIFEST = {
    "attestation_support.py": "c5074c563f06e2dddf9ed5e1d35d8feec642497660ea0defc43000231cae2b0c",
    "conftest.py": "d1299a2c4d781ffd8aa1547c9d384e43eb7d24295539b2c23ee7a49a3740b710",
    "detached_test_support.py": "5deabb6b1dadbc155d450981e2836e730574f41f83e3feb53d7d462681467295",
    "fault_injection_support.py": "bf24273c5df0101b18d9f4f21147fde69211da35ecda2c7830c6f8c35017bad6",
    "forge_test_helpers.py": "aec4e6b7b908d1ec90b4f9c23ee2ea84619a124e231d0cb1a9f53fb4d2973297",
    "runtime_support.py": "1317eecfdb7a424b0cecefe808dce719b9d2a102a30360ef813e049f16751699",
    "test_acceptance_journeys.py": "e0253db8f0d0d3c8d2ea810a5d7715fd43593a367369c3132c274554240cc03b",
    "test_activation_order.py": "c085635775089cca3fb006a6b1b4cb637bb5af76245108c133d4bbfe651345fb",
    "test_adapter_loading.py": "d8c4086464c3cd401caa2d6887b6f4ebbb44d863620f02086507d90da60a8b7c",
    "test_additional_hosts.py": "61fec93432dab4f89b3019aaffc5953468e179735ce1ca006ea4754fa6f92851",
    "test_antigravity_host.py": "f65f1d5e0d195e4a08dfc5d5d8cdc1a5261730bd692bb0c4b543cbff19f2d1c5",
    "test_antigravity_reviewer.py": "b8f838a80ff5673decdf47da605a74d51d376fdab6b3c3162bc70771dd0bc9a9",
    "test_attestation_records.py": "bc70a519e8dc148ad5ebcd75fa9f6aba56dde7c13367b963f3b92a17c9ee7740",
    "test_attestations.py": "ae092e1d8d1402ef80f83d5bbca5af3fdda0f54cc780d595e69aaa0b4ad4ffe1",
    "test_benchmark_forge.py": "f9514c55d4a0786dde357860b5b091c0ca88ca82aa7d8617a2d42d609d187536",
    "test_build_measurements.py": "79e5d29bbeb3b01ac0a80a63a00a17272b6f3fb315dd016d4fa4c4fa60e41184",
    "test_cache_publication.py": "218df403a40b42fe170ee816d0dd5de2df7f58106ac79e7d4dd55983f0698aff",
    "test_capabilities.py": "4c52e836815bcd9dc9d6ef7ccae9b7af951687f71055a76acc99ecfcf37065ce",
    "test_certificates.py": "f08364c27cedc21e7f7ee49fa021aa4f9a8e179a47907026964158d179241e69",
    "test_ci_coverage.py": "a7b80fe7503c91893f87ec2f185b32b29f6c07f8c432b604e7c66b9c4bcc1d30",
    "test_claude_plugin.py": "95a90ff0c362bd8b1d908e63e95088ff57475b594c1dd0e60b2f89eaabe62d23",
    "test_cli_helper_timeouts.py": "410b8559e77456c2c296cadd7074b905792199c3f5547c58dab7ce90520d2153",
    "test_coding_trials.py": "287d4f8f9db65113e0ca76f04637283109a1b350e8bef26151cbd8b735f787e4",
    "test_compact_evaluations.py": "0b6c8c448711a03e7a6586fece8c99f18fd4ff902c6399af6977511f7346f9d1",
    "test_compact_helpers.py": "cd01296d153b48d035cc31b4a95b9ca5536f963abe8e9e8cdbdd5438e214d1a8",
    "test_compact_plan.py": "1fa7be8aa6330369a1ba6c8ef6d5ff25878ffc02fdad4b7bf9be55f51d0693df",
    "test_compatibility_admission.py": "3cc85bdcc14f67bce7a8fe55fa6578d33ee611d3189f543cd3ebe1f43da56822",
    "test_compatibility_checks.py": "d7fa28763838a079272a3836ff9dbef1578ca820422bcf228bc3c06c31d51a0a",
    "test_compatibility_reanchor.py": "bbda8c9a5c9a3db73d3f756c2b8a31df3f6e757aac425fcae33e2474a56fc811",
    "test_compatibility_workflows.py": "d0fc49230211a2b394020f381b305da698bb84055f04a01f093baacb6abac64a",
    "test_complete_plan_admission.py": "0c86f7b4e3c15796f37322e1d679b74666e26c29249a3ca5f3df7ab9830b84fe",
    "test_completion_contracts.py": "71584908c626811fa956b62b3b3cdb6e66582b2f53edf2011c00dc60215a1300",
    "test_completion_output.py": "de271bfd5d087d20069a0b0e02a56376ebfcb028adb9757867ae23e2d5baa467",
    "test_completion_records.py": "c9ff3aa83ed15078378214237b7c7f8a88785626abae852cc573020274448481",
    "test_context_packets.py": "9dba74a38636878564a93b7778d6563ae56e875b8bcfc527fbae01b3084e969d",
    "test_context_usability.py": "596faa42c7cf495be136ab611771fdfa9798cbbdf845d951ec443dbd4dfa6282",
    "test_contract_amendments.py": "e0f70ce43404454c8933d8bfd91a0215ee16eceb66d8d2b9847112cfef73c6c7",
    "test_controlled_trials.py": "7e8a61ca6ead6394222b67adf6ded470e2a8d72ade0b56ad4157d69a1812c83e",
    "test_cross_host_resume.py": "9b5259b03de79db5ac1c9524c1b1f8849f5e4be33de70ffffe273992ad2a5ba8",
    "test_debug_record.py": "56bdb4c213e3c09d3151fcd48ef617647dc17ca659af21af868c58ed451ea597",
    "test_delivery.py": "99f42fd0f835506fa62161d3f39bddc70c7ca0454a51ebcdc36415227a4248b3",
    "test_delivery_artifacts.py": "193ccbf32609eba538f2c71015749420be187b59249402837ac79c12a4370994",
    "test_delivery_workflow.py": "60cfc74daca7546ee5914d5a78334a1d5c28b0b86664f1fb57ed9af553a6d77a",
    "test_detached_authorities.py": "253bb18464fc9cc1a828a81b2162af7c589c0f35e7ad01bb9d0665d733b7c9af",
    "test_detached_dependencies.py": "ee35c5dbdbf0bf79977af6a65862a30d624147f3d460117aa9bf62be76ed83fa",
    "test_detached_lock_anchor.py": "9d07eb040f40c9d8db16a7709ca9d4b1d73ecd1ff0f4f68a1b132a191b2cbdf2",
    "test_detached_locks.py": "2eb72e59993be97c68b0d513408408e181e6fe8a2b04c8abf4fc8d611237d313",
    "test_detached_recording.py": "172195fab98a4baa0ee5ffb3d72f5523e52b15aceeef6cea5fa6dc0161156442",
    "test_detached_recovery.py": "e14f45071d3b096660e3a8c13f6a3302f698966c49201be41b8114aff88f6cdd",
    "test_detached_resources.py": "55bde4407ab2e037688099a0e3444071cd80abf5f0d149d61b0df8eb8843b78d",
    "test_detached_setup.py": "d41741ee9ad55f7ea611b7f4f7aa0693520f3a0ed08845403fe0ed8b72cfa570",
    "test_differential_check.py": "dcafca5f7df6e6909a77a3d77d0e38ac6f483f1853b8e20a69b005729ca8c1fe",
    "test_direct.py": "2178cc56a90c88e7d909d23e4b363663bab16d13f18579e3c39b33af46ff87cd",
    "test_direct_routing.py": "5f5df2f78ca1696f8a260e86133cda874528c73895376a4e5b9c5111cb8b458a",
    "test_direct_trials.py": "58eb467db4ba289ac9a94d1ea6ec92b87ba957ff1efc3eeeca9ece7153aa643a",
    "test_directory_observations.py": "8a444d00cf2273f5e32f0722de4efe23b008e22e325ac8c5f431f2f62e2692fa",
    "test_engineering_guidance.py": "a3523370d088ee10cdbb860c071d6a7376476c777dcc035c2f3ecead878982cd",
    "test_evaluation_docs.py": "9494a7f95f4058d91c32a9834998fcd0430f784d48c03e38189ab034c8a7b483",
    "test_evaluations.py": "03564f3764fe7f18a4e9a17a250f146b781ec1103e57527a8d56cd3cf2749ce1",
    "test_evidence_discovery.py": "4c1de7e48c186ab57bbec115046632f4cd615cfaf038d019ca6c3ce031fb0d55",
    "test_example_rounds.py": "4e5e09f76dca6f25081be0cd0b490e6c77082439d320c9eea6c131081d599706",
    "test_example_rulings.py": "95675929b563e59a840f2b26115ffcd59d9f5f80a9a843325d907b00bd2e8b3f",
    "test_gate_diagnostics.py": "f9d9d1c6729c8e3f26d178fc4d98f7427eb9e6f146567be9515fc0cea49681ec",
    "test_gate_reports.py": "ec66506cd61ee4c63e3715e412db372f089cc4d498f03f7343b8eed3e004426f",
    "test_group_binding.py": "e1d08381988dac690dee00bd95cc6cbf674d71bdc9b4b22bbdd62ed934d57b57",
    "test_guardrails.py": "ac57f75638dc51c0396ebb8f15fff93dc3db2168ae9dd8197f02c538ff50560a",
    "test_handoff_authority.py": "ab0ede9e411b04cd61b697e39f28dd6234fcfdd323fdfeefd60aca63ef4c096c",
    "test_handoff_failures.py": "f8ecbdf7615df30cde264fffdd50efc6bb9e16e4337127731213df2b4282039d",
    "test_handoff_readiness.py": "3900fbfad48c9a562d99be0a959f00c1567c770cb21d315e3bf5e0b6b7206452",
    "test_handoff_transport.py": "150db166b4525e1744857c031b4244ab548c957639b7fa585d528c0bbda0ff78",
    "test_handoff_wire.py": "4c2fb34168a5dae808b37dfd9d75840da93dc9ee93bc73200db80b90c7e27b72",
    "test_heldout_contracts.py": "fcca3c9af0a5cb85ce741015477c8d9a6555b47de45a2f061819a12002a850ab",
    "test_helper_termination.py": "7cf8d3a668242d6c896c1e4b607407add0920fa853b58878b30ea36abe3cb55d",
    "test_hooks.py": "37187fd67fdf212235956298c2b52efb7a5cd344b779779628ea977c6ce983e7",
    "test_host_aware_commands.py": "1652b7e3325c2012d1f3d7f212d0c59e0bb15903854bbca240245b335a0a91e8",
    "test_host_detection.py": "ddedd474438c997bd5b3307a0763f4745c61a668f2e5c923d39cc8964fc916f0",
    "test_implementation_drift.py": "12f4cb0977c8557718015851ff1ae1a8bd7d305957d8b8e205942e453ba1fe7a",
    "test_implementation_phase_reuse.py": "f79a211e105becb4c23da1ea06a842d2fe1617bbb99fc1644195b7a6d13167db",
    "test_install_config_safety.py": "36590afa78055dc5d151346bedf486acecde17537e4c77da103b1e36dc69fb65",
    "test_installation.py": "b5d9d6614aa14b3c2e8451bfaf40333a1f74ccdc839ea401d8d2b23db60bc7c0",
    "test_installation_contract.py": "2acb191514056dbe634baf94f8ab7184097b473e0ce1f7b46c902d8632e1789e",
    "test_integrity.py": "2881e640b0554d3ae35e5b6ff10722a74530c9296e1bf887ba3a31ffcdabc566",
    "test_intent_blame.py": "303de09a9610f1e872965172b2078bd60ebd575a973b67728e3230a71989d333",
    "test_interview.py": "1a42006678a45d36068c8e5743340c11df3526b8a540f124b274ec84978884f6",
    "test_invoice_contract.py": "2e3ca21e6dd00c8efd134e66658cd2efe1816b32cc95ac41f78dcf3632832f23",
    "test_lessons.py": "a2c1fa7984bdbfbbab9b27268939aaf5ab2a30887dc828f09b2087d122648458",
    "test_lock_files.py": "5693f84d11f31f7c9793c9691d1b9f87983fc61782a52d72e42f6c78064b9d65",
    "test_mutable_state.py": "43535357d7f842c74012644a575928f33cef84f4c1df7bf8b4858f2269205b51",
    "test_mutable_state_safety.py": "4e1f3d275913bcbcd60f962eb06fed7971caac47878fead618de6a64643de3db",
    "test_mutation_gate.py": "37d3cc3dc3ca06d6f38ea40c7f00c795d16f63b2acfd927b6e20707c28529a20",
    "test_name_migration.py": "b81a20d4e2d6e60b26fa9f2a54e6d193ca4b570c1415651ce4c48808691b4e1d",
    "test_native_host_selection.py": "6c4809b81af97b05f9c639075478ffa50dcd00c2fcf458b739f9879753e0c641",
    "test_native_package_identity.py": "36415f109026c56b194b15fdde4706fe221d6ce590b5f5a9a1d4b25a3a9fc4c1",
    "test_native_process.py": "5757b225cc4aac67c81fc61b0e5f498d3ab2364c9ef0c76d7a0760bbfc84c07f",
    "test_native_workflow_trials.py": "bd4d594e3c7c624eb1eb5be19b8fddf13fceeb5f327a6c803f38516e11a7de07",
    "test_ollama_review.py": "2b69a1385ddd924e7e8cd83730d3f96e8830b9b6f58470907603440aaa38c517",
    "test_owned_verification.py": "e833084fade68ba8abfd99591aa6ade8171f6785a74c18818f7a805b330d355f",
    "test_packet_coverage_output.py": "0696fd00caa4acfdf1a6e298ac400b2672cb84a3ff1e1b9728f908f678e9b9f4",
    "test_parallel_ownership.py": "e0265620b989847bb0dc8cf60d8d5d12f62941a357c145d8da7e21cb0b2a1224",
    "test_parsed_plan_reuse.py": "75e505429caf271a7c5ea536bd5be20fe3e10d0cd84f179bc3c81cd6e7f9dd88",
    "test_patch_scope.py": "2cc1c6a2873a249cb0cc312b88897dcb6758c159651fd6c7f051f70e4240190a",
    "test_pinner_reads.py": "0cff8d5a22643e517d26c84dde1b9d5b7efdad6e100c530f8205d76896ad9498",
    "test_plan_modes.py": "4640b7d2af1ee79398a27a41e117f23c6bf12cc0acdcc3eae3e92d7450b8c1ce",
    "test_plan_names.py": "3c8b8f0937aead5e1b41bab3150d47865eadab2676f7ad1e080388cb0fd14bea",
    "test_planning_contract.py": "e26980221abcbb00f59a589e76e7a97fbfd6ab309d1ec9a478ec55380c494d2a",
    "test_portable_gate_batch.py": "a6846a59a8fd19bbf0b3de1f31b44193a7a75e84bc9f9a6eb266087587fd753d",
    "test_portable_providers.py": "a2c482bc8914195c777283fc632cbe8f7866fd4fd5b4a8d964aa1919882fd402",
    "test_pretty_workflows.py": "652af3605112149391cbb938a0e586fee78cc117e0bc743c7f2b1bea5f7e549c",
    "test_project_commands.py": "a5399b4966e9c0d942b88341c648b5cb4e04b0262f10a7c8b581ac6d08d909e0",
    "test_project_contracts.py": "4e3e147ff5ef51c0eec3fc3661d154f29bc264570d6ec3214f47ebd407dbec9c",
    "test_project_session_validation.py": "4b0df28adbb0817d732f2b5e250c26727a15785fd9f31c2a5a2498e9de8cf3ca",
    "test_proof_inputs.py": "609935d4489743ee64503ad41bf19705ebbeb335e1eb1b18cc403a3f20c6975a",
    "test_provider_diagnostics.py": "949e80f3c3877f0110873a88bd43211bd37fd65b11eacd3c3fefab9346c5a3b8",
    "test_provider_output.py": "b710ffe317500cc46974c7ac6155cbe8f56c9425bbdcee4d8189c292eb9ef083",
    "test_provider_preflight.py": "9fd2e37704fa1675ad73c5716a85247c9b7968a1da2a82fcca521530c157771d",
    "test_provider_recovery.py": "337f949247894e4d2c32edd1fc1377a35a5f71429dcf7cdb66569f5cc693b60f",
    "test_providers.py": "937617e1400a89957435aafe669ee1a2b39107c7abad012182df4e847b344306",
    "test_quality_gates.py": "db02ad5d06d439438c0f68bb261330358953f7ccd31a18ccc42751de404dbc37",
    "test_qwen_kimi_hosts.py": "f45d0007ec9545ba3821822c43bab9057418dedf6e2ceb15379050bebd6635a1",
    "test_reanchor_disclosure.py": "1c1903c4d431b3c25b0de125af33af2e74a12e1e1b8f23088d1d218ea2cc09d8",
    "test_reanchor_hardening.py": "0a2980c4289daff4dd1f93558f204ba46429e1406b8d7b7cbff0badcd7fde34e",
    "test_red_runs.py": "70e8b884473d272c521c416ac5ca2b34563b5f8c699edfda1065dd40c34aa9c5",
    "test_release.py": "544ce255694af8ce624bd2ba96ab9f9cacd2507d09393047a890dcb457228935",
    "test_release_bump.py": "a00ef4639d1998c715fd8f40d80cb36b70e8c2131226506881bc1549bb93e7ac",
    "test_release_example.py": "2e0b6c76b99e7e15e77ad7f967503c3a9c827c7f2bcb08f71a6d5c4455d964df",
    "test_release_handoff.py": "55e94f2fba503e0b19313f5b78b40457a17293c64d236390675c0b96b468bb4b",
    "test_release_identity.py": "983e5d036374f47f8002211b60bf68225b389f659ce453a4e95057734167ed8d",
    "test_repository_paths.py": "3d8e63aa6ab85c4a5b7db1c0de6c3409a81f3f5ab831122333ebceeb2deece68",
    "test_required_delivery.py": "7a38db0eb7d4031e2686ca73d8f9e40900943c3618df73fad6ebc45028e45789",
    "test_resume_context.py": "7870c696aee1fee434cf73c0c407b48762b9a9b60613b06fcea2fdd93f84d346",
    "test_resume_guidance.py": "64bf3cfad344ebcd01f667779e15fd398c1685caefbb295574b5569b7f0821aa",
    "test_retry_trial.py": "7dc38231f6157837bf5c4f6c428bb974c84971415cd55d2de751077559194a74",
    "test_review_findings.py": "1ff8ea040309fd5c5e5c9009a250aba567329c7bbd090c538c48f80790d044b3",
    "test_review_map.py": "3c71ecfe6758838b10bfb3439701d5354e7000dd8e5ee181d595bd2b699a8270",
    "test_review_map_scope.py": "2fbf0b5b2db67309cc349c8f5f83d9e87701a89f5891bfb365653b5b08265039",
    "test_review_packet.py": "bfeb1dcaeb20b87ddb385b5e9d321852f9b99e6534db832967df31f0830547a5",
    "test_risk_terms.py": "c584ee6c3d5c842ebf3089584cc4e9a425a650bbedbfffc2e69c6d6f9484542d",
    "test_rules.py": "f1138e9921ec3293e77799c00f573acd3bcc15cc2ea7bb5db18236354a61c95e",
    "test_runtime_binding.py": "833ff518ccb72a12c6d18dd9b2f9c22f192e95a9110f741edc1f03b33f9b558f",
    "test_runtime_lifecycle.py": "ffd28bc6c15c09565afe3deb4fc89405598d925886bb7be659c52a7065dc4f08",
    "test_runtime_loading.py": "53d1f1f6cdb337940edc868015ff13eefd1fb0a65633bae9761f7b073404f05c",
    "test_runtime_performance.py": "091cdb9d78ce592a0ca8f76bf8b2f464951200da1848baabe188900977c5aa68",
    "test_runtime_reuse.py": "91fe91c5ccbd9077fc4965fd3d2f547ef683a69d524ceddb654e801e36425856",
    "test_sealed_discovery.py": "643dec9c61da5a0fe580652df125b2d874152495c5f2937c1f51033de4d2655a",
    "test_sealed_tests.py": "dfe1484a0f822082f9335e7f900a26f6e4764dd41180d0640a205c1655c87352",
    "test_section_contracts.py": "de911d33ee7d8e71ba372fe540e476aac41663cce4cfc7c3a9ec100b3943ca6d",
    "test_section_groups.py": "3c2e7512337fe718d6ef403ba3c368049a86370b65106127c7143f3c8354dac4",
    "test_session_break_trials.py": "1e0265b8bcba47bcb62f41c7dd3448e0e0430903a1736b8467e5ecf3d1507b1e",
    "test_state_first.py": "b5bcd60a7fa99b3fde9aea754e1b2d1554c0320dfd8d8e44ac6c8561fcbefad6",
    "test_state_first_progress.py": "e2cb4463f68787c70a09655dec86d9582890c6a9446800db047ff452aae0ded8",
    "test_team_collaboration.py": "f9dffd4437b1800768cd0ea64d56bb10afb4a6a44c1b99d072cdec561f05dc9a",
    "test_team_config.py": "f528807a04e0ec38d7ff191b3dc91fd36b780aa26fd1d068b96c5215c93e7f0b",
    "test_team_dependencies.py": "cf88b3387082d5244874497029f00c0ef4ef7bba5981352c74e51ea503f9c60e",
    "test_team_dependency_workflows.py": "cd970df91e884e776c1b0271275f1dd97fe9337279c55008aa4d6f18b464f73d",
    "test_team_git.py": "cbe0eece349ed7d0afceae618882495fca23c7499a550847e89a58d646123b05",
    "test_team_guidance.py": "6f15ff5c3d4881ed073453c7b843a532eab9825538a5343e3c3ffe2440a6c82a",
    "test_team_plan_claims.py": "4b895c63de64d3330a4f64df8678ab645be50e879851de1c341d66df85388bcb",
    "test_team_plan_integration.py": "55e74017aab503a51d0a3b6401eaa49b4c657ef7ddf090d3aeef3c2026e763cb",
    "test_team_plan_workflows.py": "e637547ccad14470f4e72b6e3650599bae57fd14c46116ec21e5ac8d419efdd5",
    "test_team_plans.py": "05932959990c30a5cce555562e449c26d5dafac39906831e99c54f8ddb90b360",
    "test_team_protocol_upgrade.py": "b10d583dc20d8ac1be506a79cf988f572c94d8120c68a6950fdd8d225dee5fbb",
    "test_team_state.py": "4675865006dc2dd2c5a77e18fab79a8799a79615903d61225c2a5decd5114b45",
    "test_team_workflows.py": "ddc89f10a68db4621265746dad98120b8c9d9e58b22eb5273f9f202a53c4380b",
    "test_test_binding.py": "d59bd03a095b53b1d2d23e48c12eb95bd6a373af477bd38f6c77e01320304a83",
    "test_transaction_publication.py": "2adb303c9f0538a97a2fe4811538c4710720d6382b1dfd4b2192506109eafe6a",
    "test_transaction_rollback.py": "85df63794db474f791c0401d48951277abe611bf7994602f866a1dac982ee31b",
    "test_trial_hosts.py": "2c80b14e71b42118badb384363820889de9a3479588f84482c9895e3c3c9cc31",
    "test_trial_matrix.py": "54520d8161d2ec6afd20f558782cd074d7149bd7cbd89c6cc6a5c4177210ba34",
    "test_trial_plan_names.py": "da73b6ff48ff693291a910a289baf608a7b4314c0a1edc75d5dee6f0b0a9b71d",
    "test_trial_planning_roots.py": "e8968fb283b0de99963020fbdba3778d15dc7f72550fa893e3e9821ff4d4ab16",
    "test_trial_realism.py": "6697ec7495d5cad90ed4061093c6daf696bec76896ac2eb1dbc9841103da084e",
    "test_trial_workspaces.py": "de9d430219737d225d3510ceee690e8018742dd1e47a712c8bc7d89f2a812ca5",
    "test_typescript_contract.py": "56505d33575982a78c65601b31e2791fd744e4e3de9a5652e2f1b30390ced3dc",
    "test_usage_lines.py": "60554d5d4cc5db9b20db234f71f2ed8f94f08e6ef603338da648231ef4d297b9",
    "test_usertest_exhibits.py": "91d4e74cd4d704406ab7d5b5190137b347a4910755d1b092017e906ee088f06e",
    "test_verification_allowance.py": "810afedd1a0695b43b219c40d2d719f994ba0a6b4d9b882b8d10250dfc5bf2f2",
    "test_verification_contracts.py": "bd7965c419b4b62b377c4bb30b3886ec8e65cf2cd154394fe07fc3fdd10e8c66",
    "test_verification_diagnostics.py": "4f20581def7ebfe519507df6c912e234f61632128c2ad6c8ea56592a50ebdf91",
    "test_verification_history.py": "460af2872503a12d9747494e5e0a97a952548c04aff60bb4e53ee35bc7129cb7",
    "test_verification_preparation.py": "cf39fda75a6aafbc98f52d405443a16ce18a9ec312e61a6ed7d0dd93e8f1c836",
    "test_verification_receipts.py": "e9b9e1381e9c5c36a9fdcfb234574cea917c66c550c6645435cc5ab492acf18a",
    "test_verification_repositories.py": "91fcec41ffb10ca7c9ea4b7ad91189cd1c88186623790553b785bdbed2897f1d",
    "test_verification_symlinks.py": "fc9fb49dec877f67ea3efd8c81d380a5159b81128714878b4286ffc2de3f63d0",
    "test_workflow_admission.py": "57ced365ac021268cbe2545879c1451851aecd70f4baba0debd0eec3c217a4ab",
    "test_workflow_efficiency.py": "d8ea889a04eb89e0f971722bed1c2faf027397f14b1648f3ce026aebcff17200",
    "test_workflow_handoff.py": "a2b1b718471be6968dbbe260ef795a191e456f95266f3bc6ea25c597de157017",
    "test_workflow_providers.py": "53183fe751c3b1271e00f2a5672893e8f040f2f486bdb560381e186ea3c85d48",
    "test_workflow_sequences.py": "9a32ad1ddcd8981c2f4731c4cc8852de4a21c070c214da176b232cbe9a4605df",
    "test_zagrosi_skills.py": "d7b07db13ca93bb9026b3f7e7ba7152b7d412d8cb3d7540fc2f02866694e36b0"
}
# END TEST MANIFEST


def implementation_source_paths() -> dict[str, Path]:
    running_tool = _storage.absolute_path_no_follow(str(CLI_PATH))
    plugin_root = running_tool.parent.parent
    paths = {
        "tool": plugin_root / "scripts" / "zagrosi_skills.py",
        "skill": plugin_root / "skills" / _policy.SKILLS["implement"] / "SKILL.md",
        "test": plugin_root / "tests" / "test_zagrosi_skills.py",
    }
    if running_tool != paths["tool"]:
        raise _models.DetachedImplementationError(
            "unsafe-implement-source",
            "Detached mode must run from the fixed scripts/zagrosi_skills.py plugin path.",
            implement_source="tool",
            expected_implement_source_path=str(paths["tool"]),
            actual_implement_source_path=str(running_tool),
        )
    return paths


def reopen_implementation_source(source: str, path: Path) -> dict[str, Any]:
    parent_fd: int | None = None
    reopened_parent_fd: int | None = None
    try:
        parent_fd = _secure_io.open_directory_chain_no_follow(path.parent)
        parent_stat = os.fstat(parent_fd)
        raw = _secure_io.read_single_link_regular_at(parent_fd, path.name, cap=_detached_contract.IMPLEMENTATION_SOURCE_CAP)
        reopened_parent_fd = _secure_io.open_directory_chain_no_follow(path.parent)
        reopened_parent_stat = os.fstat(reopened_parent_fd)
        reopened_raw = _secure_io.read_single_link_regular_at(reopened_parent_fd, path.name, cap=_detached_contract.IMPLEMENTATION_SOURCE_CAP)
        if (
            (parent_stat.st_dev, parent_stat.st_ino) != (reopened_parent_stat.st_dev, reopened_parent_stat.st_ino)
            or raw != reopened_raw
        ):
            raise _models.DetachedImplementationError(
                "implement-source-changed",
                f"Implementation {source} source changed while its complete bytes were reopened.",
                implement_source=source,
                implement_source_path=str(path),
            )
        return {"path": str(path), "sha256": _handoff_wire.sha256_digest(raw), "size": len(raw)}
    except _models.DetachedImplementationError as exc:
        if exc.code == "implement-source-changed":
            raise
        raise _models.DetachedImplementationError(
            "unsafe-implement-source",
            f"Implementation {source} source must be a component-wise no-follow regular single-link file.",
            implement_source=source,
            implement_source_path=str(path),
            source_error_code=exc.code,
        ) from exc
    except OSError as exc:
        raise _models.DetachedImplementationError(
            "unsafe-implement-source",
            f"Implementation {source} source could not be reopened safely.",
            implement_source=source,
            implement_source_path=str(path),
        ) from exc
    finally:
        if reopened_parent_fd is not None:
            os.close(reopened_parent_fd)
        if parent_fd is not None:
            os.close(parent_fd)


def verify_detached_contract_reference(skill_path: Path) -> dict[str, Any]:
    contract_path = skill_path.parent / _detached_contract.DETACHED_CONTRACT_RELATIVE_PATH
    record = reopen_implementation_source("contract", contract_path)
    if record["sha256"] != _detached_contract.DETACHED_CONTRACT_SHA256:
        raise _models.DetachedImplementationError(
            "implement-contract-drift",
            "Detached implementation contract bytes do not match the tool-pinned complete-file sha256.",
            implement_source="contract",
            implement_source_path=record["path"],
            expected_implement_source_sha256=_detached_contract.DETACHED_CONTRACT_SHA256,
            actual_implement_source_sha256=record["sha256"],
        )
    return record


def expected_implementation_source_hashes(args: argparse.Namespace) -> dict[str, str]:
    expected: dict[str, str] = {}
    for source in _detached_contract.IMPLEMENTATION_SOURCE_NAMES:
        argument = f"--expected-implement-{source}-sha256"
        value = getattr(args, f"expected_implement_{source}_sha256", None)
        if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
            raise _models.DetachedImplementationError(
                "missing-implement-source-hash",
                f"Detached frozen-planning mode requires {argument} with an exact sha256 digest.",
                implement_source=source,
                required_argument=argument,
            )
        expected[source] = value
    return expected


def verify_implementation_tests(test_path: Path, anchor_record: dict[str, Any]) -> None:
    if not isinstance(TEST_MANIFEST, dict) or test_path.name not in TEST_MANIFEST or any(
        not isinstance(name, str) or re.fullmatch(r"[A-Za-z0-9_]+\.py", name) is None
        or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        for name, digest in TEST_MANIFEST.items()
    ):
        raise _models.DetachedImplementationError(
            "unsafe-implement-source", "Implementation test manifest is invalid.", implement_source="test",
        )
    parent_fd = _secure_io.open_directory_chain_no_follow(test_path.parent)
    try:
        for name, digest in TEST_MANIFEST.items():
            record = anchor_record if name == test_path.name else reopen_implementation_source("test", test_path.parent / name)
            if record["sha256"] != f"sha256:{digest}":
                raise _models.DetachedImplementationError(
                    "implement-source-drift", "Implementation test source no longer matches the tool-pinned manifest.",
                    implement_source="test", implement_source_path=record["path"],
                )
        reopened_fd = _secure_io.open_directory_chain_no_follow(test_path.parent)
        try:
            if _secure_io._fd_identity(reopened_fd) != _secure_io._fd_identity(parent_fd):
                raise _models.DetachedImplementationError(
                    "implement-source-changed", "Implementation test directory changed during source verification.",
                    implement_source="test", implement_source_path=str(test_path.parent),
                )
            if {name for name in os.listdir(reopened_fd) if name.endswith(".py")} != set(TEST_MANIFEST):
                raise _models.DetachedImplementationError(
                    "implement-source-drift", "Implementation test source inventory no longer matches the tool-pinned manifest.",
                    implement_source="test",
                )
        finally:
            os.close(reopened_fd)
    finally:
        os.close(parent_fd)


def reopen_implementation_sources(*, expected_hashes: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    try:
        verify_sources()
    except ImportError as exc:
        raise _models.DetachedImplementationError(
            "implement-source-drift", "Implementation runtime modules no longer match the tool-pinned manifest.",
            implement_source="tool",
        ) from exc
    records: dict[str, dict[str, Any]] = {}
    paths = implementation_source_paths()
    verify_detached_contract_reference(paths["skill"])
    for source, path in paths.items():
        record = reopen_implementation_source(source, path)
        expected_sha256 = expected_hashes.get(source) if expected_hashes is not None else None
        if expected_sha256 is not None and record["sha256"] != expected_sha256:
            raise _models.DetachedImplementationError(
                "implement-source-drift",
                f"Implementation {source} source bytes do not match the required complete-file sha256.",
                implement_source=source,
                implement_source_path=record["path"],
                expected_implement_source_sha256=expected_sha256,
                actual_implement_source_sha256=record["sha256"],
            )
        records[source] = record
    verify_implementation_tests(paths["test"], records["test"])
    return records


def implementation_source_config_fields(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for source in _detached_contract.IMPLEMENTATION_SOURCE_NAMES:
        record = records[source]
        fields[f"implement_{source}_path"] = record["path"]
        fields[f"implement_{source}_sha256"] = record["sha256"]
        fields[f"implement_{source}_size"] = record["size"]
    return fields


def verify_implementation_sources(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    paths = implementation_source_paths()
    verify_detached_contract_reference(paths["skill"])
    expected_hashes: dict[str, str] = {}
    for source in _detached_contract.IMPLEMENTATION_SOURCE_NAMES:
        path_field = f"implement_{source}_path"
        hash_field = f"implement_{source}_sha256"
        size_field = f"implement_{source}_size"
        expected_path = str(paths[source])
        expected_sha256 = config.get(hash_field)
        expected_size = config.get(size_field)
        if config.get(path_field) != expected_path:
            raise _models.DetachedImplementationError(
                "invalid-detached-config",
                f"Detached config does not bind the exact current implementation {source} source path.",
                implement_source=source,
                expected_implement_source_path=expected_path,
                actual_implement_source_path=config.get(path_field),
            )
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_sha256):
            raise _models.DetachedImplementationError(
                "invalid-detached-config",
                f"Detached config implementation {source} source sha256 is invalid.",
                implement_source=source,
            )
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 0:
            raise _models.DetachedImplementationError(
                "invalid-detached-config",
                f"Detached config implementation {source} source size is invalid.",
                implement_source=source,
            )
        expected_hashes[source] = expected_sha256
    records = reopen_implementation_sources(expected_hashes=expected_hashes)
    for source, record in records.items():
        expected_size = config[f"implement_{source}_size"]
        if record["size"] != expected_size:
            raise _models.DetachedImplementationError(
                "implement-source-drift",
                f"Implementation {source} source size no longer matches implement-setup.",
                implement_source=source,
                implement_source_path=record["path"],
                expected_implement_source_size=expected_size,
                actual_implement_source_size=record["size"],
            )
    return records
