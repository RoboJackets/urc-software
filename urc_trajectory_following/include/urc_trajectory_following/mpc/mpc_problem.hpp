#ifndef MPC_PROBLEM_HPP_
#define MPC_PROBLEM_HPP_

#include "urc_trajectory_following/mpc/reference_trajectory.hpp"
#include "urc_trajectory_following/mpc/swerve_model.hpp"

#include <Eigen/Dense>
#include <Eigen/Sparse>

#include <vector>

namespace mpc
{
/**
 * Diagonal weights of the cost  1/2 sum w * e^2  (non-negative, in the order x, y, yaw or
 * vx, vy, wz). Input weights act per step, not per second.
 */
struct MpcWeights
{
  Eigen::Vector3d state;           // tracking error at steps 1 .. N-1
  Eigen::Vector3d terminal_state;  // tracking error at step N
  Eigen::Vector3d input_tracking;  // deviation from the reference input
  Eigen::Vector3d input_rate;      // change between consecutive inputs
};

struct MpcLimits
{
  Eigen::Vector3d max_input;       // |vx|, |vy| in m/s and |wz| in rad/s
  Eigen::Vector3d max_input_rate;  // m/s^2, m/s^2 and rad/s^2
};

struct MpcProblemSettings
{
  double dt;
  int horizon_steps;
  MpcWeights weights;
  MpcLimits limits;
};

/** Per-cycle data the quadratic program is built from. */
struct ProblemInputs
{
  State initial_state;                // measured, map frame
  Input previous_input;               // last applied command
  std::vector<State> nominal_states;  // size N, linearization points x_0 .. x_{N-1}
  std::vector<Input> nominal_inputs;  // size N, linearization points u_0 .. u_{N-1}
  Reference reference;                // N + 1 states and N inputs
};

/** min 1/2 z'Pz + q'z  s.t.  l <= Az <= u, in the form QpSolver takes. */
struct QpData
{
  Eigen::SparseMatrix<double> upper_hessian;
  Eigen::VectorXd linear_cost;
  Eigen::SparseMatrix<double> constraints;
  Eigen::VectorXd lower_bound;
  Eigen::VectorXd upper_bound;
};

struct Prediction
{
  std::vector<State> states;  // x_1 .. x_N
  std::vector<Input> inputs;  // u_0 .. u_{N-1}
};

/**
 * Builds the convex QP of one MPC cycle by linearizing the swerve model about a nominal
 * trajectory.
 *
 * Variables:   z = [x_1 .. x_N, u_0 .. u_{N-1}]   (x_0 is measured, not a variable)
 * Constraints: N dynamics blocks, then N input-limit blocks, then N input-rate blocks.
 *
 * Sparsity patterns depend only on the horizon, so matrices from successive cycles can be
 * passed to QpSolver::updateMatrices.
 */
class MpcProblem
{
public:
  /** @throws std::invalid_argument if a setting is out of range */
  explicit MpcProblem(const MpcProblemSettings & settings);

  /**
   * The previous input is clamped into the input limits first, so the rate constraint on
   * u_0 stays feasible.
   * @throws std::invalid_argument if the input sizes do not match the horizon
   */
  QpData assemble(const ProblemInputs & inputs) const;

  /** @throws std::invalid_argument if the primal has the wrong size */
  Prediction unpack(const Eigen::VectorXd & primal) const;

  /**
   * Moves a primal or dual solution one step forward for warm starting: every block of N steps
   * drops its first step and repeats its last.
   * @throws std::invalid_argument if the size is not a whole number of blocks
   */
  Eigen::VectorXd shiftForward(const Eigen::VectorXd & solution) const;

private:
  MpcProblemSettings settings_;
};
}  // namespace mpc

#endif  // MPC_PROBLEM_HPP_
