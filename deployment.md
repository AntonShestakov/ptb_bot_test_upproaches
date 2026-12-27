## How it works  

- Merge to `dev` runs the tests, then deploys to **DEV**.
- Merge to `main` runs the tests, then deploys to **PROD**.
- **QAT** has no branch, so you deploy it manually from the Actions tab (_Deploy → Run workflow → qat_).
- The Docker image contains only bot/ plus requirements.txt, which .dockerignore enforces. .env and tests/ never reach the image.
- **Non-secret config** lives in `deploy/env/<env>.env`, committed to git, and CI turns it into container variables.
- **Secrets** live in AWS SSM Parameter Store under `/tgbot/<env>/`.
Every parameter there becomes an environment variable named after its last path segment, so `/tgbot/dev/TELEGRAM_BOT_TOKEN` becomes `TELEGRAM_BOT_TOKEN`. 
Adding a secret later needs no code change.
- GitHub logs into AWS through OIDC, so there are no access keys to store or rotate. Each environment gets its own IAM role, and only jobs that use the matching GitHub Environment can assume it

## Setup steps  

AWS CloudShell (the terminal icon in the AWS console) works well for the commands below, so you don't need to install anything.

1. Add the files to the repo and commit them. Check that `Dockerfile` points to your real entry point
(I assumed `python -m bot.main`). Replace the example variables in `deploy/env/*.env` with your real non-secret settings
2. Create a separate **Telegram bot per environment** in BotFather. 
This is required: a token can only be polled by one running instance, so DEV and PROD can't share one. The service is also set to stop the old task before starting the new one, which avoids Telegram "Conflict" errors during deploys.
3. Create the **AWS resources** (run once, in the region you want to use):
```commandline
aws cloudformation deploy --stack-name github-oidc --template-file infra/github-oidc.yaml

# Returns <VPC_ID>
aws ec2 describe-vpcs --filters Name=is-default,Values=true --query "Vpcs[0].VpcId" 
# Returns <SUBNET_1>,<SUBNET_2>
aws ec2 describe-subnets --filters Name=vpc-id,Values=<VPC_ID> --query "Subnets[].SubnetId" 

# Use <SUBNET_1>,<SUBNET_2> as "<SUBNET_1>,<SUBNET_2>" and it shold be subnets with an access to the Internet
# <OWNER>/<REPO> = from github url
aws cloudformation deploy --stack-name tgbot-dev \
  --template-file infra/bot-environment.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides EnvName=dev GitHubRepo=<OWNER>/<REPO> \
    OidcProviderArn=arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com \
    VpcId=<VPC_ID> SubnetIds=<SUBNET_1>,<SUBNET_2>
```
Repeat the last command with `EnvName=prod` and the stack name `tgbot-prod`, and with qat if you want it. If the account already has a GitHub OIDC provider, skip the first stack.
4. Store the secrets in the SSM console (Parameter Store → Create parameter, type _SecureString_), for example `/tgbot/dev/TELEGRAM_BOT_TOKEN`. Repeat for each environment with its own bot token.
5. **Configure GitHub:**
- Create three Environments on repository (_Settings → Environments_): `dev`, `qat` and `prod`.
- In each, add the variable `AWS_ROLE_ARN`, using `DeployRoleArn` from that environment's stack outputs (`aws cloudformation describe-stacks --stack-name tgbot-dev --query "Stacks[0].Outputs"`).
- Add a repo-level variable AWS_REGION.
- On prod, add yourself as a required reviewer if you want an approval step.
- Protect main and dev so pull requests must pass the CI workflow.
6. **Merge to `dev` and watch the run**. The first deploy creates the running service. Later deploys replace the task and roll back automatically if the new one fails to start.


## Reading console logs
Everything your bot writes to stdout/stderr goes to the CloudWatch log group /ecs/tgbot-<env>. You can read it in three ways:
- **Console**: CloudWatch → Log groups → pick the group → _Start Live Tail_ for a live stream.
- **Terminal**: `aws logs tail /ecs/tgbot-dev --follow --since 30m`
- **Search**: CloudWatch → Logs Insights, with a query like:
```
fields @timestamp, @message
| filter @message like /ERROR/
| sort @timestamp desc
| limit 50
```
Two small changes in your bot make this work well:
```python
import logging, sys

def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # httpx logs full request URLs at INFO, and those contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
```
The line format has to start with a timestamp. The task definition uses that to keep a multi-line traceback as one log entry. 
Call `setup_logging(os.environ.get("LOG_LEVEL", "INFO"))` at startup. 
The httpx lines matter because they would otherwise put your token into CloudWatch, which breaks your "never log tokens" rule.

## Things to check
- **Database:** you said no database integration is needed, but your project files list PostgreSQL and Tortoise. 
If the running bot needs a database, store `DATABASE_URL` as an SSM parameter once you have one (RDS, for example) and it will be injected automatically. 
The pipeline needs no changes.
- **CI database:** the CI workflow starts a Postgres container for `tests/integrations`. 
Adjust `TEST_DATABASE_URL` to match what your `conftest.py` reads, or delete the `services:` block if your tests use SQLite.
- **One task per environment:** the service always runs a single task, which matches how polling works. 
A deploy causes a few seconds of downtime while the old task stops and the new one starts.
- **Cost:** each environment runs one small Fargate task (0.25 vCPU, 0.5 GB) with a public IP, and costs very roughly $10–15 a month. 
Check current AWS pricing, and note that unused environments can be stopped by setting the service's desired count to 0.
- **Pinning versions:** the workflows use version tags like `@v4`. For stricter supply-chain safety, pin them to commit SHAs.
- **Custom KMS key:** if you encrypt SSM parameters with your own KMS key instead of the default, add `kms:Decrypt` for that key to the execution role (there's a comment marking the spot).

## Manage the task 
Set the service's desired task count to 0. This **stops** the task, so Fargate charges stop, and it keeps everything else in place.
```commandline
aws ecs update-service --cluster tgbot-dev --service tgbot-dev --desired-count 0
```
In the console, the equivalent is ECS → Clusters → tgbot-dev → Services → tgbot-dev → Update → set Desired tasks to 0.
  
To **start** it again, set the count back to 1:  
```commandline
aws ecs update-service --cluster tgbot-dev --service tgbot-dev --desired-count 1
```

## If you no need dev for a long time
Remove the whole environment:
1. Delete the images, because CloudFormation can't delete a repository that still has them:
```commandline
aws ecr batch-delete-image --repository-name tgbot-dev \
  --image-ids "$(aws ecr list-images --repository-name tgbot-dev --query 'imageIds[*]' --output json)"
```
2. Delete the stack:
```commandline
aws cloudformation delete-stack --stack-name tgbot-dev
```
This removes the cluster, service, roles, repository and log group. It does not delete your SSM secrets. To bring dev back, redeploy the stack with the same command as before and run the workflow.