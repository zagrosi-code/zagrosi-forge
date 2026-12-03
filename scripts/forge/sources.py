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
from . import secure_io as _secure_io
from . import storage as _storage

# BEGIN TEST MANIFEST
TEST_MANIFEST = {
    "conftest.py": "2257aefc06b24389d29b97eff74bb660b1f45f29cdcd5f9994ede82bad2d0df3",
    "detached_test_support.py": "5deabb6b1dadbc155d450981e2836e730574f41f83e3feb53d7d462681467295",
    "fault_injection_support.py": "bf24273c5df0101b18d9f4f21147fde69211da35ecda2c7830c6f8c35017bad6",
    "forge_test_helpers.py": "c4594abdba85da170f2ebd960a8052f8df43b1d697be3581ddaf5096fbdbc6a2",
    "native_admission_fixtures.py": "f12349f1326f08096006ebf6e84fd8602c3962cfb748a3a3938a2d11ef968790",
    "native_reservation_fixtures.py": "86cd4c6a4d0359b74629e29e8a4580dcfe051e57fdfe6b856105ea4a7921cd9a",
    "runtime_support.py": "1317eecfdb7a424b0cecefe808dce719b9d2a102a30360ef813e049f16751699",
    "test_acceptance_journeys.py": "03a853b408e8171736947aaa5b2c5ae2751d808783f55ba331fc4d4b8a2985f2",
    "test_adapter_loading.py": "d8c4086464c3cd401caa2d6887b6f4ebbb44d863620f02086507d90da60a8b7c",
    "test_benchmark_forge.py": "1436b31c5fc07824a903fb4a2f5bccf565059dbffa67151da7819b932c2383eb",
    "test_build_measurements.py": "cd0f59794123f81011180818d6752804aa5da73f5945326f33979f4d16609daf",
    "test_cache_publication.py": "218df403a40b42fe170ee816d0dd5de2df7f58106ac79e7d4dd55983f0698aff",
    "test_capabilities.py": "99d492d45aff4a8f118f8adb3287fbd8197645d7f2b614862f8b925fb04c05c6",
    "test_ci_coverage.py": "37853b7c1c2d9e07556f38fbab01f5175ab8fca92660e4e8cc7a5fa054919bb6",
    "test_claude_plugin.py": "9c99b706e09e88a8caa5824bae9cb2f262d416640d62766f2e8276d74cd772a8",
    "test_cli_helper_timeouts.py": "410b8559e77456c2c296cadd7074b905792199c3f5547c58dab7ce90520d2153",
    "test_coding_trials.py": "b4a88823bf51083f405eadb368a7e72033243d36b0f87d4b990348db607a3663",
    "test_compact_evaluations.py": "0b6c8c448711a03e7a6586fece8c99f18fd4ff902c6399af6977511f7346f9d1",
    "test_compact_helpers.py": "cd01296d153b48d035cc31b4a95b9ca5536f963abe8e9e8cdbdd5438e214d1a8",
    "test_compact_plan.py": "bb050abdff71b001a7740c2ee6dab074dd7742e2a89d6c0c45d72645e0ca057e",
    "test_compatibility_admission.py": "3cc85bdcc14f67bce7a8fe55fa6578d33ee611d3189f543cd3ebe1f43da56822",
    "test_compatibility_checks.py": "505263e673fab463d613118fde612d1c380c750e08104cf16224260b87105c1e",
    "test_compatibility_workflows.py": "1d400afa37e7145740634cabf9c8699b86bac3d7d9d6189f84e4432af984e0e7",
    "test_complete_plan_admission.py": "388d6949bcb8b93079acb4c4a6aa33363bae663ff3ef34091108a0f4903870e3",
    "test_completion_contracts.py": "00bc8b153463486b062ceae517d7e8499a510643dcf9120296e48631c87fed24",
    "test_completion_output.py": "bed3b361b98dc9b0da3b0691cef8e31be8a8ee14f8bad20f0b237ae23c41b90f",
    "test_completion_records.py": "f5ee919932d869a3fea0c67f5f479ff6c5bac69cfa5515f65785b63a391d9b41",
    "test_context_packets.py": "2cb431f1607d3f4f1acd0d8fc5aeb20cbecbab313c20ad7590c94b1f9db689e2",
    "test_context_usability.py": "9c58ff5e03b58c7a305060e2db00289755208bbe3e117c2d227c575bc791f1e0",
    "test_controlled_trials.py": "91e9f91bc55a4601c7ae1db5ccd362a19764a035528957435af0625c839493ed",
    "test_cross_host_resume.py": "b4308e20b080cb61bbce8f2a569104d7d26a0217de734630f9c2847ee1e62958",
    "test_delivery.py": "99f42fd0f835506fa62161d3f39bddc70c7ca0454a51ebcdc36415227a4248b3",
    "test_delivery_artifacts.py": "193ccbf32609eba538f2c71015749420be187b59249402837ac79c12a4370994",
    "test_delivery_workflow.py": "60cfc74daca7546ee5914d5a78334a1d5c28b0b86664f1fb57ed9af553a6d77a",
    "test_detached_authorities.py": "e49fad3376b6afa7fa32e46b978ba12429e933136e10f1c56549f0a2a4e6b68d",
    "test_detached_dependencies.py": "ee35c5dbdbf0bf79977af6a65862a30d624147f3d460117aa9bf62be76ed83fa",
    "test_detached_lock_anchor.py": "9d07eb040f40c9d8db16a7709ca9d4b1d73ecd1ff0f4f68a1b132a191b2cbdf2",
    "test_detached_locks.py": "8ab11e0f4e1e22dc81b40bf7ea5ed512c7b62c3a784dee504532362b54de578a",
    "test_detached_recording.py": "172195fab98a4baa0ee5ffb3d72f5523e52b15aceeef6cea5fa6dc0161156442",
    "test_detached_recovery.py": "0a28bbf0b35d9c0c80d6edddc31b8bdb7cf43ea0d3633eef6bcaf856b3db25cb",
    "test_detached_resources.py": "55bde4407ab2e037688099a0e3444071cd80abf5f0d149d61b0df8eb8843b78d",
    "test_detached_setup.py": "696e0761d5b92ef07eb45ae2acf0598774496ab473188575847fb7d4b4c57fe5",
    "test_directory_observations.py": "8a444d00cf2273f5e32f0722de4efe23b008e22e325ac8c5f431f2f62e2692fa",
    "test_engineering_guidance.py": "f2a33f3455f7df36e04b2dd5ff979095438ea0c22520bcccac2ef819bde7883b",
    "test_evaluation_docs.py": "fc54351a1ee4a9328e452750aad8fe664202fbc14aa05a687217da4ec6b7f196",
    "test_evaluations.py": "5a4f4ce677bcb8e4f1af7fa74e24f8e4b01b56f665c1621c3dec44c37458ee7f",
    "test_evidence_discovery.py": "1e2671eacebdbadda57d9f87a4570d7e1eb633574b8a01c78690d75d7bbcf0ce",
    "test_gate_diagnostics.py": "7a7ed7d49c18e427c5fddb081b7e277ccc2fd113d28f42203f063441264c9b4f",
    "test_gate_reports.py": "4986d356f1261f95771993ea10a82956895f11313b595f302766d04868317b4f",
    "test_group_binding.py": "e1d08381988dac690dee00bd95cc6cbf674d71bdc9b4b22bbdd62ed934d57b57",
    "test_handoff_authority.py": "ef0711726d228f55b01bc4f5518527058ec5686668ec03c1459b2a7700ab6a2c",
    "test_handoff_failures.py": "f8ecbdf7615df30cde264fffdd50efc6bb9e16e4337127731213df2b4282039d",
    "test_handoff_readiness.py": "3900fbfad48c9a562d99be0a959f00c1567c770cb21d315e3bf5e0b6b7206452",
    "test_handoff_transport.py": "150db166b4525e1744857c031b4244ab548c957639b7fa585d528c0bbda0ff78",
    "test_handoff_wire.py": "4c2fb34168a5dae808b37dfd9d75840da93dc9ee93bc73200db80b90c7e27b72",
    "test_heldout_contracts.py": "fcca3c9af0a5cb85ce741015477c8d9a6555b47de45a2f061819a12002a850ab",
    "test_helper_termination.py": "7cf8d3a668242d6c896c1e4b607407add0920fa853b58878b30ea36abe3cb55d",
    "test_host_aware_commands.py": "30bdeb69c05424197c81f6177a74d9f7cb0206542ec28d8df82022db61904926",
    "test_host_detection.py": "dd1769d4158960ca795f6507df0b149afd386475f11691062a33125b7653687a",
    "test_implementation_drift.py": "12f4cb0977c8557718015851ff1ae1a8bd7d305957d8b8e205942e453ba1fe7a",
    "test_implementation_phase_reuse.py": "f79a211e105becb4c23da1ea06a842d2fe1617bbb99fc1644195b7a6d13167db",
    "test_install_config_safety.py": "7214d15f4410b4b5d49bf1be558c83c2e713d2c2d7bb2c90f776814b53d247ba",
    "test_installation.py": "cd5fe061a727769e3e4d7c64503b21c29750e412a5d6f2c3a70e9c1b008971e1",
    "test_installation_contract.py": "fba4e29c418f5c1c1426d8be6e114a192d67facca3e8cc135c30e9f8d25e80fc",
    "test_interview.py": "8e32056374b22a4247f916c3da205ceebd084ce66da0d79a2edebf4f0df4198b",
    "test_invoice_contract.py": "2e3ca21e6dd00c8efd134e66658cd2efe1816b32cc95ac41f78dcf3632832f23",
    "test_mutable_state.py": "c2a1bd08ce23094d4001a7e1998beac79c4c4ecf06f39dcf84a821ad86287b9e",
    "test_mutable_state_safety.py": "03b956534c4837d187dc19e43e99d673c1004a4ed7628e92abbf80c87f944f25",
    "test_native_host_selection.py": "5b19ecb408ab7379caa24d3bbb220f0855dff001f8ee764259d2804f73cf36eb",
    "test_native_package_identity.py": "1f4666b3b8c50e96828c3b8ee36485fabf440dd5437af8949f63bfba3f5aa524",
    "test_native_process.py": "5757b225cc4aac67c81fc61b0e5f498d3ab2364c9ef0c76d7a0760bbfc84c07f",
    "test_native_workflow_trials.py": "478eda26946e4456a0ab7fe4276de005fadcb5b1073ff11d1c4ce1d3aa83a876",
    "test_owned_verification.py": "c23850c286dfb8cda322fe445e51b1935836af7bf8bed1ff842cc497c63dbb4b",
    "test_packet_coverage_output.py": "cfa377f0148f1794a2afef2b5cf8176c63ba77c55640f791952cba5cf2b864d5",
    "test_parallel_ownership.py": "e0265620b989847bb0dc8cf60d8d5d12f62941a357c145d8da7e21cb0b2a1224",
    "test_parsed_plan_reuse.py": "75e505429caf271a7c5ea536bd5be20fe3e10d0cd84f179bc3c81cd6e7f9dd88",
    "test_patch_scope.py": "82bd87e4c55bc14b72966437b3b1c223c976157b9048262f01663b6a8d0161f6",
    "test_pinner_reads.py": "ab0537c27f4f539cea64088e93edc1bcf48e4555f551ccf7d927ac23f7bdc24e",
    "test_plan_modes.py": "4640b7d2af1ee79398a27a41e117f23c6bf12cc0acdcc3eae3e92d7450b8c1ce",
    "test_plan_names.py": "f21e5d069e19c2d107e970b4d4413a43078985086bfb1df43c2c61082c04c4b2",
    "test_planning_contract.py": "a538b7e7435b97a800412ecb7e229dc0d5610c42f6852bf8d334cf2a1fefe80d",
    "test_portable_gate_batch.py": "a6846a59a8fd19bbf0b3de1f31b44193a7a75e84bc9f9a6eb266087587fd753d",
    "test_pretty_workflows.py": "2ddb457d800eda419a31720369c644efba63882ce2a1323910f8cdcbdace53fe",
    "test_project_commands.py": "b65902d31a3e3a0ead83dbe54e54f95e1e22c78135c0b2ee4b015c04b287aae9",
    "test_project_contracts.py": "c7d695bb85222caa6c68a555f34a2de30e378f8ff04f43f23a58b905095d5af3",
    "test_project_session_validation.py": "4b0df28adbb0817d732f2b5e250c26727a15785fd9f31c2a5a2498e9de8cf3ca",
    "test_provider_diagnostics.py": "949e80f3c3877f0110873a88bd43211bd37fd65b11eacd3c3fefab9346c5a3b8",
    "test_provider_output.py": "b710ffe317500cc46974c7ac6155cbe8f56c9425bbdcee4d8189c292eb9ef083",
    "test_provider_preflight.py": "a3fa436618ef71de5f5afbec5abff4831af0e0b3e4c4bb2456e5e1540fab872e",
    "test_provider_recovery.py": "337f949247894e4d2c32edd1fc1377a35a5f71429dcf7cdb66569f5cc693b60f",
    "test_providers.py": "937617e1400a89957435aafe669ee1a2b39107c7abad012182df4e847b344306",
    "test_quality_gates.py": "4b6bdb5dc9b982bc30a73c6e3354ae62b5e623bb196e4eff7b7513b97510a147",
    "test_release.py": "d16f0ad9b4997bf97bf5b7115fce6c69fc1e81644a5e3f99807fee4cec740d55",
    "test_release_bump.py": "2c45fabd1c2c52762b72e2f000e546d04fa830ad958ce333a6674401104ff930",
    "test_release_example.py": "cfecbf42d04298d829b9c11931808abecdb5f8ce1b9863f57ab155570a1d6b2a",
    "test_release_handoff.py": "55e94f2fba503e0b19313f5b78b40457a17293c64d236390675c0b96b468bb4b",
    "test_release_identity.py": "2a2bbbd03bc07e7ece8b6c5f1f4c6ae7d271b7bfa41a0f8fe218da14c2e232db",
    "test_repository_paths.py": "3d8e63aa6ab85c4a5b7db1c0de6c3409a81f3f5ab831122333ebceeb2deece68",
    "test_required_delivery.py": "7a38db0eb7d4031e2686ca73d8f9e40900943c3618df73fad6ebc45028e45789",
    "test_resume_context.py": "5aa47690740f0d1db589d1ea526f99c54de7541ae038641967aae610cc2df9b7",
    "test_resume_guidance.py": "47b7dec34868ecff68296b11db9becaefa682f920a024a3308ad1a3ea17851d1",
    "test_retry_trial.py": "7dc38231f6157837bf5c4f6c428bb974c84971415cd55d2de751077559194a74",
    "test_risk_terms.py": "c584ee6c3d5c842ebf3089584cc4e9a425a650bbedbfffc2e69c6d6f9484542d",
    "test_runtime_binding.py": "4ac1838dede6edee46661f332d6af210d70cd9e5067b2867941bb0c87e0b9aba",
    "test_runtime_lifecycle.py": "ffd28bc6c15c09565afe3deb4fc89405598d925886bb7be659c52a7065dc4f08",
    "test_runtime_loading.py": "b8b77461891f3cad76e1f5842a838d6f408f7b8e8e0e1fc45b13d003b95e668a",
    "test_runtime_performance.py": "091cdb9d78ce592a0ca8f76bf8b2f464951200da1848baabe188900977c5aa68",
    "test_runtime_reuse.py": "91fe91c5ccbd9077fc4965fd3d2f547ef683a69d524ceddb654e801e36425856",
    "test_section_contracts.py": "de911d33ee7d8e71ba372fe540e476aac41663cce4cfc7c3a9ec100b3943ca6d",
    "test_section_groups.py": "3c2e7512337fe718d6ef403ba3c368049a86370b65106127c7143f3c8354dac4",
    "test_session_break_trials.py": "34e6702ff5ec265bdd38ad16b517b3b8349b8aeff881beb2bc6b82ba9e718a3a",
    "test_state_first.py": "b5bcd60a7fa99b3fde9aea754e1b2d1554c0320dfd8d8e44ac6c8561fcbefad6",
    "test_state_first_progress.py": "7e7afc6fadb1b6ebbe0f55b480b30240e050ea1825442f1abe0685270e2e7062",
    "test_team_collaboration.py": "75cfcb0a4cc8764a09466c3af86b4611769ddf4d16861e2a8274bdb2a959c17e",
    "test_team_config.py": "c9d28c024567afe132bad6004a4a9e94412c89e3e87e3573564f50268db2e2ef",
    "test_team_dependencies.py": "cf88b3387082d5244874497029f00c0ef4ef7bba5981352c74e51ea503f9c60e",
    "test_team_dependency_workflows.py": "ee4c41f0620d15464f8b0ae8ae1e38d7d734c722c78ddcdb4eadb284add3dccb",
    "test_team_git.py": "ed1357d74e4544c08aa217d8cf051bb1d4c8c58b9ba4c40476842424df2e16c5",
    "test_team_guidance.py": "aace81c501bfb19c739590c4ce7cda8ea25ae1b1fcda598e372510a22778681c",
    "test_team_plan_claims.py": "4b895c63de64d3330a4f64df8678ab645be50e879851de1c341d66df85388bcb",
    "test_team_plan_integration.py": "76c350040515844ca57ae87a03c75edab903c7145a68827700ed37197ac1fc3c",
    "test_team_plan_workflows.py": "e637547ccad14470f4e72b6e3650599bae57fd14c46116ec21e5ac8d419efdd5",
    "test_team_plans.py": "299a4e0c0f31953c686111a59fdee1d5e41fe936f7f341ad087aff10b7cf4b36",
    "test_team_protocol_upgrade.py": "c4aa3f701b79bc7ba73f42a7f3936655c6e647d168ec40d4e4f060555a80f83b",
    "test_team_state.py": "8aa682196ec102adfa0a004c2dcbc1ac5efde018569f523802f52b3ab78d4ed1",
    "test_team_workflows.py": "e95e9187f23100fd485cf8152bb66a21704d998d6cccaaec0ab398a581b64338",
    "test_test_binding.py": "f4c7ff64fae2ce6e71ea31764cc3d4f9fdea07daf3e4f287bf891f996ab74fce",
    "test_transaction_publication.py": "63b96db4468d89051690b6c4a813af6e3cb316452700ddba9f7c9586d3ac5f7d",
    "test_transaction_rollback.py": "85df63794db474f791c0401d48951277abe611bf7994602f866a1dac982ee31b",
    "test_trial_hosts.py": "2c80b14e71b42118badb384363820889de9a3479588f84482c9895e3c3c9cc31",
    "test_trial_matrix.py": "54520d8161d2ec6afd20f558782cd074d7149bd7cbd89c6cc6a5c4177210ba34",
    "test_trial_plan_names.py": "f2cf2cb6c85f185979670692bf0a7333318448ce6f0c949ce212d6e0a32505be",
    "test_trial_planning_roots.py": "e8968fb283b0de99963020fbdba3778d15dc7f72550fa893e3e9821ff4d4ab16",
    "test_trial_realism.py": "f14d4364d3525b2221e9d2ce9a814a0a671e290871a995ab300affdb597b28a7",
    "test_trial_suite_attempt_lineage.py": "1d18e5011fbb2a265e8b40d48df74bca4cacb9f898f555ef70967b3ed66ef6d9",
    "test_trial_suite_binary_reads.py": "cad60f3f1bd685dbe50b8173d69deb1f8d693dc54b7115cfce62323249004d66",
    "test_trial_suite_cancellation.py": "fd7fa74d78f95adaa0b7b93b168a02b2763a8771c539884b42a0122d2dd481f9",
    "test_trial_suite_cleanup_guard.py": "4f6d652e45b4f19c82828ccabb80a278b89bb97e74484c49b19f2bc630ab1e6f",
    "test_trial_suite_cleanup_review.py": "e22de2df7ae6459e86e00d9e63da24ad36a93faf43f128374bb4d9234de0995a",
    "test_trial_suite_cli.py": "0982bb62ad80415e7076da2cfe2fd83cfea88d62fdd097f0d1da2c78e2241059",
    "test_trial_suite_cli_identity.py": "ba2bf0252043a2f3fa7e3aec21b8785d5c7568439e0eb1f76b486e42f75bd96f",
    "test_trial_suite_comparison.py": "1c5661f4943525b81182116e2441b26fd8938b3e8d41c1754c464ec21744bc53",
    "test_trial_suite_comparison_lineage.py": "c2dfb6a5a5e0e37f3d1f921a820668806f316cce23babfbc5f49c70e19b2416b",
    "test_trial_suite_docker.py": "e574fbaaaf77c22bce826711a6929ecaa9385ffa3288687129c2a76651c1e0df",
    "test_trial_suite_empty_baseline.py": "f26156c7cfab66408d5b5be2eb517f2b989d14e32a411f2663983fd4e27e7500",
    "test_trial_suite_entry_preservation.py": "e50bebfd1809fef5a8d17032248e62c77589de97856c9b6010f06b4b7db50562",
    "test_trial_suite_entry_selection.py": "7d05b4bf0e641ae40d89e0acad7233f5000733a8c16be2ae175ee1a6311692ec",
    "test_trial_suite_execution.py": "117221d28bb340d6da99812b5e9e0a6e600908cfcd714624182be91d73ab9dc3",
    "test_trial_suite_git_quiescence.py": "c1f3e65d15fba576e5919c01f4834c5549ff9364b6129d72ac25e7b303c0928e",
    "test_trial_suite_inventory.py": "871ff27b5c979ea0ed357e336f20fd6a4bc30f014dcbc43c2832b383f5cf4c92",
    "test_trial_suite_isolation.py": "4c1e96062ecfb9c20106330ac1ca2ca9cedeb59e7308cd0f46908f25d8eb34dd",
    "test_trial_suite_manifest.py": "70b3ee83f608643d5757df9f9c90c6be33ee041ef05e964e4f5072b535fc0f56",
    "test_trial_suite_matrix_cli.py": "2c9cd52323abaff0abe36b05e15032a1b00e9ea61c5db8b9a7fa8e74e7957dc5",
    "test_trial_suite_native_events.py": "1f401da0929e2391818d3319aa19cb3f61c267ebf09d674b235c8aa48d5e9cbb",
    "test_trial_suite_native_layout.py": "8444958e4633cd5d77f75a7caaa1f77122f07abe167612140fa197191d519be9",
    "test_trial_suite_native_lineage.py": "b1857c249eb6b511508df968e3317b04fc0acb7bc6f80fea181761a4fd90cfdf",
    "test_trial_suite_native_loading.py": "b43d8ed625b33f5285fc1248d94a17e26c6cb4c9bcf8cd0d6c036faa42535f95",
    "test_trial_suite_native_preflight.py": "3613732a70efeb0194a9175a78edc8a656a24ce6077852170fa5cd3d689c30be",
    "test_trial_suite_native_preparation.py": "17b4e00b7c082c601585233174d5e8234baccd5853e77e17f689b3daff2e2fb8",
    "test_trial_suite_native_runtime.py": "e4537e69ed4b7015a67a489fefd85cc11e358a8c5b7fc2b9459eb9923997cba0",
    "test_trial_suite_probes.py": "6371d93ac2e624fe6052fc95cdb8400955d34b940c4182d9c94922c8eb43167b",
    "test_trial_suite_qualification.py": "09731949215b0bc81c39df5007157f3d5e2d44013ecb712e1a273943d2bb9279",
    "test_trial_suite_reservation.py": "592f898fa34b6421f33ff800c722f1377328d475b0d76d40853fdc4f12dcb86d",
    "test_trial_suite_resource_bounds.py": "b7d7cb09491b3d0774cd20f5687fb561ebbb5205200546e35ffc93e10d89bb9b",
    "test_trial_suite_review_boundaries.py": "62503ad6662248f1b59b7634af3050cc2e2f739d23339c80d20f2d114ac1d546",
    "test_trial_suite_setup_readback.py": "c43cece17a709237ed117d616a880b5217543f8489f8b8b641a181070d3359f8",
    "test_trial_suite_windows_identity.py": "fe8c896178bdd65938c8738e913145b62cf348a8a68c4ad3074a05d40c30d66c",
    "test_trial_suite_workflow.py": "77a3434713c5def66cc4fad30f30135989b09e11ef507ef517215abefcb948e4",
    "test_trial_workspaces.py": "56f3cf95406268ec2dd6b413b1bf54ff1f6bca7f0f0b60fe9f8e3f80dc5b008d",
    "test_typescript_contract.py": "56505d33575982a78c65601b31e2791fd744e4e3de9a5652e2f1b30390ced3dc",
    "test_verification_allowance.py": "576bc323c75fb4da6dcf3ef77652d9a2f78f39c0d859dbfec28094e7928bd4f3",
    "test_verification_contracts.py": "76bb8151b2e64010f25b1d7cc60a96f4b4acba65cb7da1c257140546e5977314",
    "test_verification_diagnostics.py": "4be1f230788e533995d86604ebe310be66bb6ab1fd4d99d22086e9fa7f8d6eed",
    "test_verification_history.py": "7ffa2aa865845bc664403b94d0d4f699bfd213ca64ca08e6b9150f06461e5893",
    "test_verification_preparation.py": "9eab45ea6a4ecf91bb4fbcd63e8a986f83b5cb5a487ad6ab3db4b44be6d75241",
    "test_verification_receipts.py": "3e215bc3a73326c3db49a3d58f926548d2a98a0da15769e9b4a21ddd5e9448ed",
    "test_verification_repositories.py": "f3b16d6c3a8a41eb4876dafe542e8d6a0e56c8e8cf33f6b93929765bfd3cd603",
    "test_verification_symlinks.py": "c722812b7b97b365765a0e33789d3c0c767ae6d2faf9785741fce66dbbb0a3a2",
    "test_workflow_admission.py": "a02a13a709a13c8553891a8431a0b7c11063cf72d9bb321f397d5e121b111cba",
    "test_workflow_efficiency.py": "62667731a222795652e27f2e2daa08fbb611c0d7f00e80988d27039a3981a374",
    "test_workflow_handoff.py": "df05ed94edf06bdd4b36c9bde177461d6da73ae23d6c92127c5d13b30ba5c3a2",
    "test_workflow_sequences.py": "7a9fd3be2278fc3f3f97739aa438cf73380fc92261ca42fa59a4d8dd72353672",
    "test_zagrosi_skills.py": "89f0b1d22fcbb9c8cd3091faf2eac6b0cab80ab66d183d9a2f1a43623d1fc7a9",
    "trial_suite_assessment_cases.py": "abedd1a573fd16c1cfde16691544766bbaebd813d658d8e9f671d4af5d01f218",
    "trial_suite_client_lock_cases.py": "3b45a423647a6f5cd9ca51d734c8719e095bb7dec42252c54214eff132ad084c",
    "trial_suite_dependency_admission_cases.py": "b24d62b45cc0abc27e1ac9cf3bcbeb6c5ede894e4c300d2d6b7fdc78604c6e38",
    "trial_suite_fixtures.py": "72833dd8628d76c265699c6a02c5007864d66c5cffe8b6d23d1bddf65a29d276",
    "trial_suite_lineage_review_cases.py": "9ae97f6fc60f3296d4b4ebbca83a451329f2e52cc9276aa8b38c6b8fe8f27712",
    "trial_suite_observation_cases.py": "756d5a29c97f2b1e2e042fd1cb1a739aef1a60a02a0fd164b2c0bfa37a0065af",
    "trial_suite_observation_client_cases.py": "3231146344bbb66fa474d6860559523f064a945392738d0aa75f0f00a49d6cb3",
    "trial_suite_observation_client_review_cases.py": "3dfaf5889cf26c9127706fd9088f5b0f815fc41ff4167cd9e8876a7e5b77b125",
    "trial_suite_prepare_cases.py": "158fc4cf1d90d2a9b9ad9ba6a4db80ce89526e8d2be40e36905e2519890b09c7",
    "trial_suite_prepare_review_cases.py": "eef7f760bf04065245d1b254b29a074ef0a773da6db808c071be2738f4734c07"
}
# END TEST MANIFEST


def implementation_source_paths() -> dict[str, Path]:
    running_tool = _storage.absolute_path_no_follow(str(CLI_PATH))
    plugin_root = running_tool.parent.parent
    paths = {
        "tool": plugin_root / "scripts" / "zagrosi_skills.py",
        "skill": plugin_root / "skills" / "zagrosi-implement" / "SKILL.md",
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
