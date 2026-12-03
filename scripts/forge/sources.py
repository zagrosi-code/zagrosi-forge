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
    "attestation_support.py": "444ab50507e3d8e38bffd774048b3a0fa38bf26154be79c1ab5a324ff780d0f2",
    "conftest.py": "9f1b02cc0a03711973ecdcc58eaaea58297a617c64e271fbda994571a9ad236a",
    "detached_test_support.py": "5deabb6b1dadbc155d450981e2836e730574f41f83e3feb53d7d462681467295",
    "fault_injection_support.py": "bf24273c5df0101b18d9f4f21147fde69211da35ecda2c7830c6f8c35017bad6",
    "forge_test_helpers.py": "f19f1e3f8915e58421ecc5d7b7ca4dd6905cbb7837e5b55340af471e1f473bfb",
    "runtime_support.py": "1317eecfdb7a424b0cecefe808dce719b9d2a102a30360ef813e049f16751699",
    "test_acceptance_journeys.py": "03a853b408e8171736947aaa5b2c5ae2751d808783f55ba331fc4d4b8a2985f2",
    "test_adapter_loading.py": "d8c4086464c3cd401caa2d6887b6f4ebbb44d863620f02086507d90da60a8b7c",
    "test_attestation_records.py": "8eeb3ad428915c698e8f33b12b5392a3b299ecba96fa239a9947ef41a1fa87b0",
    "test_attestations.py": "4b7f5f0d557fc81bbab75401cb423a028c36139efddc3f8219ba0eb8d739a5e7",
    "test_benchmark_forge.py": "1436b31c5fc07824a903fb4a2f5bccf565059dbffa67151da7819b932c2383eb",
    "test_build_measurements.py": "91963726a592276657010f2f253e319efa98fe071075ed31fa1933e4c3b02460",
    "test_cache_publication.py": "218df403a40b42fe170ee816d0dd5de2df7f58106ac79e7d4dd55983f0698aff",
    "test_capabilities.py": "99d492d45aff4a8f118f8adb3287fbd8197645d7f2b614862f8b925fb04c05c6",
    "test_certificates.py": "b67bd587051a67e7b3b2ed62bbee72c6e1208b0c8a791b4ff741b037f052c74f",
    "test_ci_coverage.py": "37853b7c1c2d9e07556f38fbab01f5175ab8fca92660e4e8cc7a5fa054919bb6",
    "test_claude_plugin.py": "7bf30dcb9f611079edd7be21168ddd078ecac0ac97db83b24bf3f74d0baec647",
    "test_cli_helper_timeouts.py": "410b8559e77456c2c296cadd7074b905792199c3f5547c58dab7ce90520d2153",
    "test_coding_trials.py": "b4a88823bf51083f405eadb368a7e72033243d36b0f87d4b990348db607a3663",
    "test_compact_evaluations.py": "0b6c8c448711a03e7a6586fece8c99f18fd4ff902c6399af6977511f7346f9d1",
    "test_compact_helpers.py": "cd01296d153b48d035cc31b4a95b9ca5536f963abe8e9e8cdbdd5438e214d1a8",
    "test_compact_plan.py": "19d5722d478c4cdaa68069d5ef3528cfd8b8ff7a4a62b62c64c691857f8cc5bb",
    "test_compatibility_admission.py": "3cc85bdcc14f67bce7a8fe55fa6578d33ee611d3189f543cd3ebe1f43da56822",
    "test_compatibility_checks.py": "505263e673fab463d613118fde612d1c380c750e08104cf16224260b87105c1e",
    "test_compatibility_workflows.py": "6abc4f6f95cdd56d72f1e3dd196924c5a322a5493074cd18c5d769696d705648",
    "test_complete_plan_admission.py": "c1970619eba0c37ac2140de95ed48ab4fb3d0968177e0ee49ccc07b814638197",
    "test_completion_contracts.py": "00bc8b153463486b062ceae517d7e8499a510643dcf9120296e48631c87fed24",
    "test_completion_output.py": "c31f32e58b94f2847024184aea585ed42d7ec2a5e8d69ede0f8f86b748ea8ff2",
    "test_completion_records.py": "337406141244793fea150728789f4c0242e69daccd1ff7277923014240b13b89",
    "test_context_packets.py": "2cb431f1607d3f4f1acd0d8fc5aeb20cbecbab313c20ad7590c94b1f9db689e2",
    "test_context_usability.py": "9c58ff5e03b58c7a305060e2db00289755208bbe3e117c2d227c575bc791f1e0",
    "test_controlled_trials.py": "36ce0c3fa1ff57e6d119c6309e58be9ae475d019588fcc0155999595e50ed9eb",
    "test_cross_host_resume.py": "ffa9cb24c590a90be1a53bb221f4549ea4cf662b3d559af52407ce6c47209e3d",
    "test_debug_record.py": "428a572c5d3dc5873f94c489805521640e1b8aa9666de524b980476475ba6214",
    "test_delivery.py": "99f42fd0f835506fa62161d3f39bddc70c7ca0454a51ebcdc36415227a4248b3",
    "test_delivery_artifacts.py": "193ccbf32609eba538f2c71015749420be187b59249402837ac79c12a4370994",
    "test_delivery_workflow.py": "60cfc74daca7546ee5914d5a78334a1d5c28b0b86664f1fb57ed9af553a6d77a",
    "test_detached_authorities.py": "c29a1294303779b962ddff3a9401d6c6b5d4505fc78aebe739b7f4f5919e22c2",
    "test_detached_dependencies.py": "ee35c5dbdbf0bf79977af6a65862a30d624147f3d460117aa9bf62be76ed83fa",
    "test_detached_lock_anchor.py": "9d07eb040f40c9d8db16a7709ca9d4b1d73ecd1ff0f4f68a1b132a191b2cbdf2",
    "test_detached_locks.py": "2eb72e59993be97c68b0d513408408e181e6fe8a2b04c8abf4fc8d611237d313",
    "test_detached_recording.py": "172195fab98a4baa0ee5ffb3d72f5523e52b15aceeef6cea5fa6dc0161156442",
    "test_detached_recovery.py": "0a28bbf0b35d9c0c80d6edddc31b8bdb7cf43ea0d3633eef6bcaf856b3db25cb",
    "test_detached_resources.py": "55bde4407ab2e037688099a0e3444071cd80abf5f0d149d61b0df8eb8843b78d",
    "test_detached_setup.py": "696e0761d5b92ef07eb45ae2acf0598774496ab473188575847fb7d4b4c57fe5",
    "test_differential_check.py": "c433354e1878fca925347f7afb47fc6218987b59e7749274658d9f740ef684e8",
    "test_direct.py": "9851f035c5f99d41121a7bf0fd02f78a4f209d64224ab07638634bc36d46cfab",
    "test_direct_routing.py": "b185b30d389f22c40fc6469efa9b5cdfebe08b34f38a4243e4f301896bb8374a",
    "test_direct_trials.py": "183733daf13f6a9200775aa2becf2ca24564db7d6a227a1cccc09407e47e1e3d",
    "test_directory_observations.py": "8a444d00cf2273f5e32f0722de4efe23b008e22e325ac8c5f431f2f62e2692fa",
    "test_engineering_guidance.py": "73749c55d4b3bbd1f4d6cf37c223f9418168b3ede426ac914cf8cec52a98c880",
    "test_evaluation_docs.py": "fc54351a1ee4a9328e452750aad8fe664202fbc14aa05a687217da4ec6b7f196",
    "test_evaluations.py": "7f1a9aae3de9d6fc8dcaebe218251af7641a787b9919a203befab6bf98c3b366",
    "test_evidence_discovery.py": "4c1de7e48c186ab57bbec115046632f4cd615cfaf038d019ca6c3ce031fb0d55",
    "test_example_rounds.py": "097f7848bba0c6359816bcd95f407bb90eac3749dcc2457ee6ce7ebc4e519f08",
    "test_example_rulings.py": "5e03162e9a36e29077a474bcf9bd016c816f6841dcab5038fbff494071f93335",
    "test_gate_diagnostics.py": "b90ba5222b7037037f8ea15d0329a4491e50391f1680e7074d3de80cc4c6620b",
    "test_gate_reports.py": "ec66506cd61ee4c63e3715e412db372f089cc4d498f03f7343b8eed3e004426f",
    "test_group_binding.py": "e1d08381988dac690dee00bd95cc6cbf674d71bdc9b4b22bbdd62ed934d57b57",
    "test_handoff_authority.py": "573d47956e760666c8d0bcf8d86acc65f3e953947ba9ae1eecdb1d687d5aa4df",
    "test_handoff_failures.py": "f8ecbdf7615df30cde264fffdd50efc6bb9e16e4337127731213df2b4282039d",
    "test_handoff_readiness.py": "3900fbfad48c9a562d99be0a959f00c1567c770cb21d315e3bf5e0b6b7206452",
    "test_handoff_transport.py": "150db166b4525e1744857c031b4244ab548c957639b7fa585d528c0bbda0ff78",
    "test_handoff_wire.py": "4c2fb34168a5dae808b37dfd9d75840da93dc9ee93bc73200db80b90c7e27b72",
    "test_heldout_contracts.py": "fcca3c9af0a5cb85ce741015477c8d9a6555b47de45a2f061819a12002a850ab",
    "test_helper_termination.py": "7cf8d3a668242d6c896c1e4b607407add0920fa853b58878b30ea36abe3cb55d",
    "test_hooks.py": "105510ff28a53d61254cd18b0b41ff00152f6590e00073cb2a7703268d4d596c",
    "test_host_aware_commands.py": "30bdeb69c05424197c81f6177a74d9f7cb0206542ec28d8df82022db61904926",
    "test_host_detection.py": "dd1769d4158960ca795f6507df0b149afd386475f11691062a33125b7653687a",
    "test_implementation_drift.py": "12f4cb0977c8557718015851ff1ae1a8bd7d305957d8b8e205942e453ba1fe7a",
    "test_implementation_phase_reuse.py": "f79a211e105becb4c23da1ea06a842d2fe1617bbb99fc1644195b7a6d13167db",
    "test_install_config_safety.py": "7214d15f4410b4b5d49bf1be558c83c2e713d2c2d7bb2c90f776814b53d247ba",
    "test_installation.py": "a8038ce8997a688fc27ac999062a855fde19a0adea178c16901576feda6c6090",
    "test_installation_contract.py": "b9a3c6df98bd94f46059ed1f9b29ef7dcd914f222570a1a9957804532d4000c6",
    "test_integrity.py": "d3ed8b2cc6c361d94b6640588fc6c65928c44c99d3e93396259da3ff6be36946",
    "test_intent_blame.py": "27b1dc5464a6df3a75e5174515086054493d2a5a875ceab010e0209d4354ff35",
    "test_interview.py": "479c77684f87982e2bd781d0bd2da39aaa27fda245980f51ed41f746e8d45fc5",
    "test_invoice_contract.py": "2e3ca21e6dd00c8efd134e66658cd2efe1816b32cc95ac41f78dcf3632832f23",
    "test_lessons.py": "700ef46c8dee4fc91ab6649262558dd60bedeab37d7bc8b32d601b054e31c78e",
    "test_mutable_state.py": "c2a1bd08ce23094d4001a7e1998beac79c4c4ecf06f39dcf84a821ad86287b9e",
    "test_mutable_state_safety.py": "03b956534c4837d187dc19e43e99d673c1004a4ed7628e92abbf80c87f944f25",
    "test_mutation_gate.py": "0d7e5007735914fabb1f1d7141e95ecd6a380d73b0dc431eaf9b59c9ee67ec13",
    "test_native_host_selection.py": "61ebd865921c6ccf42ac4f3b14c66b3a10e983f7a01b7079e78b2b377f285507",
    "test_native_package_identity.py": "1f4666b3b8c50e96828c3b8ee36485fabf440dd5437af8949f63bfba3f5aa524",
    "test_native_process.py": "5757b225cc4aac67c81fc61b0e5f498d3ab2364c9ef0c76d7a0760bbfc84c07f",
    "test_native_workflow_trials.py": "478eda26946e4456a0ab7fe4276de005fadcb5b1073ff11d1c4ce1d3aa83a876",
    "test_owned_verification.py": "1c7f7c056afcfe6d24891db54efe0c1c55f9b773b9f26edc4393e83252602513",
    "test_packet_coverage_output.py": "cfa377f0148f1794a2afef2b5cf8176c63ba77c55640f791952cba5cf2b864d5",
    "test_parallel_ownership.py": "e0265620b989847bb0dc8cf60d8d5d12f62941a357c145d8da7e21cb0b2a1224",
    "test_parsed_plan_reuse.py": "75e505429caf271a7c5ea536bd5be20fe3e10d0cd84f179bc3c81cd6e7f9dd88",
    "test_patch_scope.py": "2cc1c6a2873a249cb0cc312b88897dcb6758c159651fd6c7f051f70e4240190a",
    "test_pinner_reads.py": "0cff8d5a22643e517d26c84dde1b9d5b7efdad6e100c530f8205d76896ad9498",
    "test_plan_modes.py": "4640b7d2af1ee79398a27a41e117f23c6bf12cc0acdcc3eae3e92d7450b8c1ce",
    "test_plan_names.py": "f21e5d069e19c2d107e970b4d4413a43078985086bfb1df43c2c61082c04c4b2",
    "test_planning_contract.py": "e26980221abcbb00f59a589e76e7a97fbfd6ab309d1ec9a478ec55380c494d2a",
    "test_portable_gate_batch.py": "a6846a59a8fd19bbf0b3de1f31b44193a7a75e84bc9f9a6eb266087587fd753d",
    "test_pretty_workflows.py": "d895138a93f83068a1b143388cd6d04ae9ec75e629c32b8940d0d0d89bbd92f3",
    "test_project_commands.py": "b65902d31a3e3a0ead83dbe54e54f95e1e22c78135c0b2ee4b015c04b287aae9",
    "test_project_contracts.py": "c7d695bb85222caa6c68a555f34a2de30e378f8ff04f43f23a58b905095d5af3",
    "test_project_session_validation.py": "4b0df28adbb0817d732f2b5e250c26727a15785fd9f31c2a5a2498e9de8cf3ca",
    "test_proof_inputs.py": "666dd3dfd0ec65f838effd8677b5dc3a8e2d9d5c2cde30233d6bd08fa73d3e53",
    "test_provider_diagnostics.py": "949e80f3c3877f0110873a88bd43211bd37fd65b11eacd3c3fefab9346c5a3b8",
    "test_provider_output.py": "b710ffe317500cc46974c7ac6155cbe8f56c9425bbdcee4d8189c292eb9ef083",
    "test_provider_preflight.py": "a3fa436618ef71de5f5afbec5abff4831af0e0b3e4c4bb2456e5e1540fab872e",
    "test_provider_recovery.py": "337f949247894e4d2c32edd1fc1377a35a5f71429dcf7cdb66569f5cc693b60f",
    "test_providers.py": "937617e1400a89957435aafe669ee1a2b39107c7abad012182df4e847b344306",
    "test_quality_gates.py": "4b6bdb5dc9b982bc30a73c6e3354ae62b5e623bb196e4eff7b7513b97510a147",
    "test_release.py": "d3298284c19b74fa3061a35aadffc813ddab41135d061b6c4c3ac849e1c80af1",
    "test_release_bump.py": "a00ef4639d1998c715fd8f40d80cb36b70e8c2131226506881bc1549bb93e7ac",
    "test_release_example.py": "cfecbf42d04298d829b9c11931808abecdb5f8ce1b9863f57ab155570a1d6b2a",
    "test_release_handoff.py": "55e94f2fba503e0b19313f5b78b40457a17293c64d236390675c0b96b468bb4b",
    "test_release_identity.py": "2a2bbbd03bc07e7ece8b6c5f1f4c6ae7d271b7bfa41a0f8fe218da14c2e232db",
    "test_repository_paths.py": "3d8e63aa6ab85c4a5b7db1c0de6c3409a81f3f5ab831122333ebceeb2deece68",
    "test_required_delivery.py": "7a38db0eb7d4031e2686ca73d8f9e40900943c3618df73fad6ebc45028e45789",
    "test_resume_context.py": "8b170248ccb2f798e67c925b68a44b00540bc370d763c07f0c585f3163f042db",
    "test_resume_guidance.py": "511ef100ccc44d168bd7fc52badf0c8aa915be8822f9aeb3adcf3a1822623aa1",
    "test_retry_trial.py": "7dc38231f6157837bf5c4f6c428bb974c84971415cd55d2de751077559194a74",
    "test_review_map.py": "4b287a1e68e126449037a6575d1630a01cf75c24a591f0e00a3b9d3dadb49628",
    "test_risk_terms.py": "c584ee6c3d5c842ebf3089584cc4e9a425a650bbedbfffc2e69c6d6f9484542d",
    "test_runtime_binding.py": "833ff518ccb72a12c6d18dd9b2f9c22f192e95a9110f741edc1f03b33f9b558f",
    "test_runtime_lifecycle.py": "ffd28bc6c15c09565afe3deb4fc89405598d925886bb7be659c52a7065dc4f08",
    "test_runtime_loading.py": "53d1f1f6cdb337940edc868015ff13eefd1fb0a65633bae9761f7b073404f05c",
    "test_runtime_performance.py": "091cdb9d78ce592a0ca8f76bf8b2f464951200da1848baabe188900977c5aa68",
    "test_runtime_reuse.py": "91fe91c5ccbd9077fc4965fd3d2f547ef683a69d524ceddb654e801e36425856",
    "test_sealed_tests.py": "f995d042bb0ed652c07e90eb908fcb42c217321d85e9302a6221e9a443fbcf71",
    "test_section_contracts.py": "de911d33ee7d8e71ba372fe540e476aac41663cce4cfc7c3a9ec100b3943ca6d",
    "test_section_groups.py": "3c2e7512337fe718d6ef403ba3c368049a86370b65106127c7143f3c8354dac4",
    "test_session_break_trials.py": "34e6702ff5ec265bdd38ad16b517b3b8349b8aeff881beb2bc6b82ba9e718a3a",
    "test_state_first.py": "b5bcd60a7fa99b3fde9aea754e1b2d1554c0320dfd8d8e44ac6c8561fcbefad6",
    "test_state_first_progress.py": "7e7afc6fadb1b6ebbe0f55b480b30240e050ea1825442f1abe0685270e2e7062",
    "test_team_collaboration.py": "81e3f149d08b554fc05bb89c994fc6275c40a567afef4360207403d161b81b10",
    "test_team_config.py": "c9d28c024567afe132bad6004a4a9e94412c89e3e87e3573564f50268db2e2ef",
    "test_team_dependencies.py": "cf88b3387082d5244874497029f00c0ef4ef7bba5981352c74e51ea503f9c60e",
    "test_team_dependency_workflows.py": "ee4c41f0620d15464f8b0ae8ae1e38d7d734c722c78ddcdb4eadb284add3dccb",
    "test_team_git.py": "ed1357d74e4544c08aa217d8cf051bb1d4c8c58b9ba4c40476842424df2e16c5",
    "test_team_guidance.py": "f27a2f5715d1e97c03738fd9d0476b498ea4aa4747760be10e366959c203362f",
    "test_team_plan_claims.py": "4b895c63de64d3330a4f64df8678ab645be50e879851de1c341d66df85388bcb",
    "test_team_plan_integration.py": "76c350040515844ca57ae87a03c75edab903c7145a68827700ed37197ac1fc3c",
    "test_team_plan_workflows.py": "e637547ccad14470f4e72b6e3650599bae57fd14c46116ec21e5ac8d419efdd5",
    "test_team_plans.py": "299a4e0c0f31953c686111a59fdee1d5e41fe936f7f341ad087aff10b7cf4b36",
    "test_team_protocol_upgrade.py": "c4aa3f701b79bc7ba73f42a7f3936655c6e647d168ec40d4e4f060555a80f83b",
    "test_team_state.py": "8aa682196ec102adfa0a004c2dcbc1ac5efde018569f523802f52b3ab78d4ed1",
    "test_team_workflows.py": "96c1379947a3e29c84984fa293ecc2035e2e51dcf52d9735f61115c49a38381f",
    "test_test_binding.py": "d59bd03a095b53b1d2d23e48c12eb95bd6a373af477bd38f6c77e01320304a83",
    "test_transaction_publication.py": "63b96db4468d89051690b6c4a813af6e3cb316452700ddba9f7c9586d3ac5f7d",
    "test_transaction_rollback.py": "85df63794db474f791c0401d48951277abe611bf7994602f866a1dac982ee31b",
    "test_trial_hosts.py": "2c80b14e71b42118badb384363820889de9a3479588f84482c9895e3c3c9cc31",
    "test_trial_matrix.py": "54520d8161d2ec6afd20f558782cd074d7149bd7cbd89c6cc6a5c4177210ba34",
    "test_trial_plan_names.py": "da73b6ff48ff693291a910a289baf608a7b4314c0a1edc75d5dee6f0b0a9b71d",
    "test_trial_planning_roots.py": "e8968fb283b0de99963020fbdba3778d15dc7f72550fa893e3e9821ff4d4ab16",
    "test_trial_realism.py": "f14d4364d3525b2221e9d2ce9a814a0a671e290871a995ab300affdb597b28a7",
    "test_trial_workspaces.py": "de9d430219737d225d3510ceee690e8018742dd1e47a712c8bc7d89f2a812ca5",
    "test_typescript_contract.py": "56505d33575982a78c65601b31e2791fd744e4e3de9a5652e2f1b30390ced3dc",
    "test_verification_allowance.py": "122093298578cde9de99cc17ad5296cea04f7117a03f1fb469f519d43c246ee7",
    "test_verification_contracts.py": "2548cfffb72861896f2878a2a5ab30d614ccd10b488805c8a4bb039019bde833",
    "test_verification_diagnostics.py": "4f20581def7ebfe519507df6c912e234f61632128c2ad6c8ea56592a50ebdf91",
    "test_verification_history.py": "4e9c99dc7a387bf65be37eadcc68b6bfc786006c068a8b9df3a0a15f5d90c672",
    "test_verification_preparation.py": "cf39fda75a6aafbc98f52d405443a16ce18a9ec312e61a6ed7d0dd93e8f1c836",
    "test_verification_receipts.py": "30c17803d0eed45f9f931cd347d7bb79e6adac5ea78eacfc144c0a7f39cb5c2b",
    "test_verification_repositories.py": "91fcec41ffb10ca7c9ea4b7ad91189cd1c88186623790553b785bdbed2897f1d",
    "test_verification_symlinks.py": "fc9fb49dec877f67ea3efd8c81d380a5159b81128714878b4286ffc2de3f63d0",
    "test_workflow_admission.py": "c54ebe335786445b183c52caa9bb5f4023dac78cc4ae337beaf13e04b5143318",
    "test_workflow_efficiency.py": "d8ea889a04eb89e0f971722bed1c2faf027397f14b1648f3ce026aebcff17200",
    "test_workflow_handoff.py": "a1c24ab87639a2eecc02ebf42e94399b9d53d1afb02a122806cf9eafa0178f72",
    "test_workflow_sequences.py": "b1f18dff1358350530bbb3dcaabb8910c7d12fca9c8934278719c00be43e67f0",
    "test_zagrosi_skills.py": "83f576f3229347db56f5dacba14d3e6da6da8cf243162398d5b9b6932c1223ac"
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
