
#include<algorithm>
#include <cmath>
#include <urc_path_planning/gradient_descent_smoother.hpp>

namespace urc_path_planning {



    GradientDescentSmoother::GradientDescentSmoother(SmoothingParameters parameters) : parameters_(parameters) {}

    nav_msgs::msg::Path GradientDescentSmoother::smooth(const nav_msgs::msg::Path & original_path) const {
        nav_msgs::msg::Path smoothed_path = original_path;

        if (smoothed_path.poses.size() < 3) {
            return smoothed_path;
        }

        //capping at the safety limit
        for (std::size_t iteration = 0; iteration < parameters_.maximum_iterations; iteration++) {
            double maximum_change = 0.0;

            for (std::size_t index = 1; index + 1 < smoothed_path.poses.size(); index++) {

                const auto & original = original_path.poses[index].pose.position;


                const auto & previous = smoothed_path.poses[index - 1].pose.position;

                auto & current = smoothed_path.poses[index].pose.position;

                const auto & next = smoothed_path.poses[index + 1].pose.position;


                const double old_x = current.x;
                const double old_y = current.y;


                current.x += parameters_.data_weight * (original.x - current.x)
                    + parameters_.smoothness_weight * (previous.x + next.x - 2.0 * current.x);

                current.y += parameters_.data_weight * (original.y - current.y)
                    + parameters_.smoothness_weight * (previous.y + next.y - 2.0 * current.y);


                const double point_change = std::hypot(current.x - old_x, current.y - old_y);

                maximum_change = std::max(maximum_change, point_change);
            }


            if (maximum_change < parameters_.tolerance) {
                break;
            }
        }

        return smoothed_path;
    }
}
