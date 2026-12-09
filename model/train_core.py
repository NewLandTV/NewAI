"""The shared local LoRA setup and padded, masked training loop."""


def load_lora(base_path, dtype, *, targets=('q_proj', 'v_proj')):
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM

    base = AutoModelForCausalLM.from_pretrained(base_path, local_files_only=True, trust_remote_code=False,
                                                use_safetensors=True, dtype=dtype)
    return get_peft_model(base, LoraConfig(task_type='CAUSAL_LM', r=8, lora_alpha=16, lora_dropout=.05,
                                           target_modules=list(targets), fan_in_fan_out=base.config.model_type == 'gpt2'))


def make_trainer(args, model, tokenizer, train, validation, *, callbacks=None, adapter_only=False, keep=2):
    import torch
    from transformers import Trainer, TrainingArguments

    def collate(batch):
        longest = max(len(sample['input_ids']) for sample in batch)

        def pad(sample, name, value):
            return sample[name] + [value] * (longest - len(sample[name]))

        return dict(input_ids=torch.tensor([pad(x, 'input_ids', tokenizer.pad_token_id) for x in batch]),
                    attention_mask=torch.tensor([[1] * len(x['input_ids']) + [0] * (longest - len(x['input_ids'])) for x in batch]),
                    labels=torch.tensor([pad(x, 'labels', -100) for x in batch]))

    training = TrainingArguments(output_dir=str(args.out), num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch, per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.accumulate, learning_rate=args.learning_rate,
        eval_strategy='epoch', save_strategy='epoch', save_total_limit=keep, logging_steps=4,
        load_best_model_at_end=True, metric_for_best_model='eval_loss', greater_is_better=False,
        gradient_checkpointing=args.mode == 'lora', gradient_checkpointing_kwargs={'use_reentrant': False},
        report_to=[], use_cpu=args.cpu, disable_tqdm=True, seed=42, save_only_model=adapter_only)
    return Trainer(model=model, args=training, train_dataset=train, eval_dataset=validation,
                   processing_class=tokenizer, data_collator=collate, callbacks=callbacks)
