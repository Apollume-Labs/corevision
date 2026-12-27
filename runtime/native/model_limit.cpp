// ng_model_limit HOST:PORT MODEL VERSION
// Prints how many pictures Triton takes for this model in one request.
//
// A program of its own, because nvinferserver has another build of the same client inside: both in one
// process would mix.
#include <algorithm>
#include <iostream>
#include <memory>

#include "grpc_client.h"

int main(int argc, char **argv) {
  if (argc != 4) return 2;
  std::unique_ptr<triton::client::InferenceServerGrpcClient> client;
  inference::ModelConfigResponse answer;
  auto error = triton::client::InferenceServerGrpcClient::Create(&client, argv[1]);
  // The client calls it milliseconds, but counts microseconds.
  constexpr uint64_t timeout = 4'000'000;
  if (error.IsOk()) error = client->ModelConfig(&answer, argv[2], argv[3], {}, timeout);
  if (!error.IsOk()) {
    std::cerr << error.Message() << std::endl;
    return 1;
  }
  // 0 stands for a model that knows no batches.
  std::cout << std::max(1, static_cast<int>(answer.config().max_batch_size())) << std::endl;
}
