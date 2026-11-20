#include "urc_trajectory_following/mpc/mpc_problem.hpp"

#include <cstddef>
#include <stdexcept>
#include <tuple>
#include <utility>

namespace mpc
{
namespace
{
using Triplet = Eigen::Triplet<double>;
using Bounds = std::pair<Eigen::VectorXd, Eigen::VectorXd>;

constexpr int kBlock = 3;  // scalars per State and per Input
static_assert(State::RowsAtCompileTime == kBlock && Input::RowsAtCompileTime == kBlock);

/** x_{k+1} = A x_k + B u_k + c, exact at the nominal point it was built about. */
struct AffineStep
{
  Eigen::Matrix3d state_jacobian;
  Eigen::Matrix3d input_jacobian;
  State offset;
};

int variableCount(int horizon) {return 2 * kBlock * horizon;}
int constraintCount(int horizon) {return 3 * kBlock * horizon;}
int stateColumn(int k) {return kBlock * (k - 1);}  // k in [1, N]
int inputColumn(int horizon, int k) {return kBlock * (horizon + k);}  // k in [0, N - 1]
int dynamicsRow(int k) {return kBlock * k;}
int inputLimitRow(int horizon, int k) {return kBlock * (horizon + k);}
int inputRateRow(int horizon, int k) {return kBlock * (2 * horizon + k);}

void validate(const MpcProblemSettings & settings)
{
  const MpcWeights & weights = settings.weights;
  const bool weights_valid =
    (weights.state.array() >= 0.0).all() && (weights.terminal_state.array() >= 0.0).all() &&
    (weights.input_tracking.array() >= 0.0).all() && (weights.input_rate.array() >= 0.0).all();
  const bool limits_valid = (settings.limits.max_input.array() > 0.0).all() &&
    (settings.limits.max_input_rate.array() > 0.0).all();
  if (settings.dt <= 0.0 || settings.horizon_steps < 1 || !weights_valid || !limits_valid) {
    throw std::invalid_argument(
            "MPC settings need dt > 0, at least one step, weights >= 0 and limits > 0");
  }
}

void requireHorizonSizes(int horizon, const ProblemInputs & inputs)
{
  const auto n = static_cast<std::size_t>(horizon);
  if (inputs.nominal_states.size() != n || inputs.nominal_inputs.size() != n ||
    inputs.reference.states.size() != n + 1 || inputs.reference.inputs.size() != n)
  {
    throw std::invalid_argument("problem inputs do not match the horizon length");
  }
}

std::vector<AffineStep> linearizeAlongNominal(const ProblemInputs & inputs, double dt)
{
  std::vector<AffineStep> steps;
  for (std::size_t k = 0; k < inputs.nominal_states.size(); ++k) {
    const State & state = inputs.nominal_states[k];
    const Input & input = inputs.nominal_inputs[k];
    const LinearizedStep jacobians = linearize(state, input, dt);
    steps.push_back(
      {jacobians.state_jacobian, jacobians.input_jacobian,
        step(state, input, dt) - jacobians.state_jacobian * state -
        jacobians.input_jacobian * input});
  }
  return steps;
}

void addDiagonal(
  std::vector<Triplet> & triplets, int row, int column, const Eigen::Vector3d & values)
{
  for (int i = 0; i < kBlock; ++i) {
    triplets.emplace_back(row + i, column + i, values[i]);
  }
}

// All nine entries are stored, so the sparsity pattern does not depend on the values.
void addBlock(std::vector<Triplet> & triplets, int row, int column, const Eigen::Matrix3d & block)
{
  for (int i = 0; i < kBlock; ++i) {
    for (int j = 0; j < kBlock; ++j) {
      triplets.emplace_back(row + i, column + j, block(i, j));
    }
  }
}

Eigen::SparseMatrix<double> toSparse(int rows, int columns, const std::vector<Triplet> & triplets)
{
  Eigen::SparseMatrix<double> matrix(rows, columns);
  matrix.setFromTriplets(triplets.begin(), triplets.end());
  return matrix;
}

Eigen::SparseMatrix<double> buildUpperHessian(const MpcProblemSettings & settings)
{
  const int horizon = settings.horizon_steps;
  const MpcWeights & weights = settings.weights;
  std::vector<Triplet> triplets;
  for (int k = 1; k <= horizon; ++k) {
    const int column = stateColumn(k);
    addDiagonal(triplets, column, column, k == horizon ? weights.terminal_state : weights.state);
  }
  for (int k = 0; k < horizon; ++k) {
    // (u_k - u_{k-1})^2 terms: every input but the last appears in two of them.
    const double rate_terms = k + 1 < horizon ? 2.0 : 1.0;
    const int column = inputColumn(horizon, k);
    addDiagonal(
      triplets, column, column, weights.input_tracking + rate_terms * weights.input_rate);
    if (k > 0) {
      addDiagonal(triplets, inputColumn(horizon, k - 1), column, -weights.input_rate);
    }
  }
  return toSparse(variableCount(horizon), variableCount(horizon), triplets);
}

Eigen::VectorXd buildLinearCost(
  const MpcProblemSettings & settings, const Reference & reference, const Input & previous_input)
{
  const int horizon = settings.horizon_steps;
  const MpcWeights & weights = settings.weights;
  Eigen::VectorXd cost(variableCount(horizon));
  for (int k = 1; k <= horizon; ++k) {
    const Eigen::Vector3d & weight = k == horizon ? weights.terminal_state : weights.state;
    cost.segment<kBlock>(stateColumn(k)) = -weight.cwiseProduct(reference.states[k]);
  }
  for (int k = 0; k < horizon; ++k) {
    cost.segment<kBlock>(inputColumn(horizon, k)) =
      -weights.input_tracking.cwiseProduct(reference.inputs[k]);
  }
  cost.segment<kBlock>(inputColumn(horizon, 0)) -=
    weights.input_rate.cwiseProduct(previous_input);
  return cost;
}

Eigen::SparseMatrix<double> buildConstraintMatrix(
  int horizon, const std::vector<AffineStep> & steps)
{
  const Eigen::Vector3d ones = Eigen::Vector3d::Ones();
  std::vector<Triplet> triplets;
  for (int k = 0; k < horizon; ++k) {
    const int input_column = inputColumn(horizon, k);
    addDiagonal(triplets, dynamicsRow(k), stateColumn(k + 1), ones);
    if (k > 0) {
      addBlock(triplets, dynamicsRow(k), stateColumn(k), -steps[k].state_jacobian);
    }
    addBlock(triplets, dynamicsRow(k), input_column, -steps[k].input_jacobian);
    addDiagonal(triplets, inputLimitRow(horizon, k), input_column, ones);
    addDiagonal(triplets, inputRateRow(horizon, k), input_column, ones);
    if (k > 0) {
      addDiagonal(triplets, inputRateRow(horizon, k), inputColumn(horizon, k - 1), -ones);
    }
  }
  return toSparse(constraintCount(horizon), variableCount(horizon), triplets);
}

Bounds buildBounds(
  const MpcProblemSettings & settings, const std::vector<AffineStep> & steps,
  const State & initial_state, const Input & previous_input)
{
  const int horizon = settings.horizon_steps;
  const MpcLimits & limits = settings.limits;
  const Eigen::Vector3d max_change = limits.max_input_rate * settings.dt;
  Eigen::VectorXd lower(constraintCount(horizon));
  Eigen::VectorXd upper(constraintCount(horizon));
  for (int k = 0; k < horizon; ++k) {
    // x_0 is measured, so A_0 x_0 moves to the right-hand side.
    const State dynamics_rhs =
      k == 0 ? (steps[0].offset + steps[0].state_jacobian * initial_state).eval() : steps[k].offset;
    lower.segment<kBlock>(dynamicsRow(k)) = dynamics_rhs;
    upper.segment<kBlock>(dynamicsRow(k)) = dynamics_rhs;

    lower.segment<kBlock>(inputLimitRow(horizon, k)) = -limits.max_input;
    upper.segment<kBlock>(inputLimitRow(horizon, k)) = limits.max_input;

    const Input rate_center = k == 0 ? previous_input : Input::Zero().eval();
    lower.segment<kBlock>(inputRateRow(horizon, k)) = rate_center - max_change;
    upper.segment<kBlock>(inputRateRow(horizon, k)) = rate_center + max_change;
  }
  return {lower, upper};
}
}  // namespace

MpcProblem::MpcProblem(const MpcProblemSettings & settings)
: settings_(settings)
{
  validate(settings);
}

QpData MpcProblem::assemble(const ProblemInputs & inputs) const
{
  const int horizon = settings_.horizon_steps;
  requireHorizonSizes(horizon, inputs);

  const Eigen::Vector3d & max_input = settings_.limits.max_input;
  const Input previous_input = inputs.previous_input.cwiseMax(-max_input).cwiseMin(max_input);
  const std::vector<AffineStep> steps = linearizeAlongNominal(inputs, settings_.dt);

  QpData qp;
  qp.upper_hessian = buildUpperHessian(settings_);
  qp.linear_cost = buildLinearCost(settings_, inputs.reference, previous_input);
  qp.constraints = buildConstraintMatrix(horizon, steps);
  std::tie(qp.lower_bound, qp.upper_bound) =
    buildBounds(settings_, steps, inputs.initial_state, previous_input);
  return qp;
}

Prediction MpcProblem::unpack(const Eigen::VectorXd & primal) const
{
  const int horizon = settings_.horizon_steps;
  if (primal.size() != variableCount(horizon)) {
    throw std::invalid_argument("primal solution has the wrong size");
  }
  Prediction prediction;
  for (int k = 0; k < horizon; ++k) {
    prediction.states.push_back(primal.segment<kBlock>(stateColumn(k + 1)));
    prediction.inputs.push_back(primal.segment<kBlock>(inputColumn(horizon, k)));
  }
  return prediction;
}

Eigen::VectorXd MpcProblem::shiftForward(const Eigen::VectorXd & solution) const
{
  const int block = kBlock * settings_.horizon_steps;
  if (solution.size() == 0 || solution.size() % block != 0) {
    throw std::invalid_argument("solution is not a whole number of horizon blocks");
  }
  const int kept = block - kBlock;
  Eigen::VectorXd shifted = solution;
  for (int start = 0; start < solution.size(); start += block) {
    shifted.segment(start, kept) = solution.segment(start + kBlock, kept);
  }
  return shifted;
}
}  // namespace mpc
